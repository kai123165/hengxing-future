from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from backend.app import main
from backend.app.acceptance import budget_allowance, compile_criteria, delivery_status
from backend.app.contracts import Evidence, Requirements
from backend.app.experience import harvest, retrieve, set_status, validate_and_activate
from backend.app.loop import loop_record
from backend.app.semantic_review import merge
from backend.app.store import Store, now
from backend.app.supervisor import Supervisor
from backend.app.validator import validate
from backend.tests.fixtures import fixture_plan
from backend.tests.test_core import REQ, wait


def test_explicit_budget_and_walking_requirements_have_executable_checks():
    req = Requirements(**REQ, budget_policy='strict', hard_constraints=['步行不超过20分钟', '必去天坛'])
    assert budget_allowance(req) == 0
    plan = fixture_plan(req, 1, 'normal')
    plan.activities[1].travel_mode = 'walking'
    plan.activities[1].transfer_minutes = 30
    report = validate(plan, req, [])
    assert {'INTENT_WALK_LIMIT', 'INTENT_VISIT_MISSING'} <= {i['code'] for i in report['issues']}
    assert next(c for c in compile_criteria(req) if c['id'] == 'budget')['level'] == 'hard'


def test_missing_semantic_review_stays_visible_in_delivery():
    report = merge({'status': 'pass', 'issues': []}, {'status': 'unknown'})
    assert report['status'] == 'unknown'
    assert report['issues'][0]['code'] == 'SEMANTIC_REVIEW_UNAVAILABLE'
    assert delivery_status({'status': 'estimated_draft', 'validation': report}) == 'draft'


def test_soft_preference_review_requires_an_actual_activity_for_a_pass():
    from backend.app.acceptance import evaluate
    req = Requirements(**REQ, preferences=['想轻松一点', '想拍照'])
    plan = fixture_plan(req, 1, 'normal')
    report = {'issues': [], 'semantic_review': {'status': 'pass', 'preference_checks': [
        {'criterion_id': 'rule-3', 'status': 'warn', 'detail': '两段市内接驳较紧', 'activity_ids': [plan.activities[1].id]},
        {'criterion_id': 'rule-4', 'status': 'pass', 'detail': '已经安排拍照', 'activity_ids': ['missing-activity']},
    ]}}
    checks = {row['text']: row for row in evaluate(plan, req, report)}
    assert checks['想轻松一点']['status'] == 'warn'
    assert checks['想轻松一点']['findings'] == [{'detail': '两段市内接驳较紧'}]
    assert checks['想拍照']['status'] == 'unknown'


@pytest.mark.parametrize('policy,expected', [('reference', 'completed'), ('strict', 'waiting_user')])
def test_runtime_respects_budget_policy(monkeypatch, policy, expected):
    with TestClient(main.app) as client:
        sid = client.post('/api/sessions').json()['id']
        created = client.post(f'/api/sessions/{sid}/runs', json={
            'requirements': {**REQ, 'budget_cents': 190000, 'budget_policy': policy},
            'request_id': 'budget-policy-'+policy}).json()
        run = wait(client, created['id'])
        assert run['status'] == expected, run.get('failure')
        assert run['acceptance_criteria']
        if policy == 'strict':
            assert not any(e['event_type'] == 'report.ready' for e in run['events'])
        else:
            assert run['quality_metrics']['delivery_status'] == 'draft'
            assert not run['quality_metrics']['fully_verified']


def save_repair(db, req, run_id):
    run = {'id': run_id, 'session_id': 'session-'+run_id}
    plan = fixture_plan(req, 2, 'normal')
    broken = plan.model_copy(deep=True)
    broken.version = 1
    broken.activities[1].start = broken.activities[0].start
    original = validate(broken, req, [])
    final = merge(validate(plan, req, []), {'status': 'pass', 'summary': '意图一致', 'issues': []})
    history = [loop_record(broken, original, None, None, '生成首版'),
               loop_record(plan, final, original, broken.model_dump(mode='json'), '重排接驳')]
    record = {'id': 'plan-'+run_id, 'run_id': run_id, 'session_id': run['session_id'],
              'plan': plan.model_dump(mode='json'), 'validation': final}
    db.put('plans', record)
    ev = Evidence(id='e-'+run_id, provider='fixture', source_type='simulated', queried_at=now())
    db.put('evidence', {**ev.model_dump(mode='json'), 'run_id': run_id})
    return harvest(db, run, record, history, [ev])[0]


def test_experience_requires_distinct_cases_then_retrieves_and_can_be_disabled(tmp_path):
    db = Store(tmp_path/'experience.db')
    req = Requirements(**{**REQ, 'budget_cents': 300000})
    first = save_repair(db, req, 'first')
    assert first['status'] == 'candidate'
    assert retrieve(db, req, data_scope='simulated') == []
    duplicate = save_repair(db, req, 'same-condition')
    assert duplicate['status'] == 'candidate'
    other = req.model_copy(update={'budget_cents': 310000})
    active = save_repair(db, other, 'different-condition')
    assert active['status'] == 'active'
    hit = retrieve(db, req, data_scope='simulated')[0]
    assert hit['id'] == active['id'] and hit['match_reason']
    assert retrieve(db, req, data_scope='real') == []
    disabled = set_status(db, active['id'], active['revision'], 'disabled')
    assert retrieve(db, req, data_scope='simulated') == []
    with pytest.raises(ValueError, match='刷新'):
        validate_and_activate(db, active['id'], active['revision'])
    assert validate_and_activate(db, disabled['id'], disabled['revision'])['validation']['passed']
    record = db.get('plans', 'plan-first')
    record['plan']['activities'][1]['start'] = record['plan']['activities'][0]['start']
    db.put('plans', record)
    current = db.get('experiences', active['id'])
    result = validate_and_activate(db, current['id'], current['revision'])
    assert not result['validation']['passed'] and result['experience']['status'] == 'candidate'
    db.db.close()


@pytest.mark.asyncio
async def test_planner_receives_only_selected_experience_and_acceptance():
    req = Requirements(**REQ)
    lesson = {'id': 'schedule:rail:real:v1', 'text': '先倒排赶车边界'}
    class Model:
        async def json(self, instruction, data, **kwargs):
            assert data['repair_experiences'] == [lesson]
            assert data['acceptance_criteria'] == compile_criteria(req)
            return fixture_plan(req, 1, 'normal').model_dump(mode='json')
    await Supervisor(Model()).plan(req, [], 1, diagnostic={'repair_experiences': [lesson]})


def test_workbench_changed_preferences_continue_with_fresh_checks(monkeypatch):
    calls = []
    async def plan(req, evidence, version, previous=None, diagnostic=None):
        calls.append(req.preferences)
        return fixture_plan(req, version, 'normal')
    monkeypatch.setattr(main.coordinator.supervisor, 'plan', plan)
    with TestClient(main.app) as client:
        sid = client.post('/api/sessions').json()['id']
        first = client.post(f'/api/sessions/{sid}/runs', json={'requirements': REQ, 'request_id': 'before-change'}).json()
        first = wait(client, first['id'])
        second = client.post(f'/api/sessions/{sid}/runs', json={
            'requirements': {**REQ, 'preferences': ['就近用餐']}, 'request_id': 'after-change'}).json()
        second = wait(client, second['id'])
        assert second['status'] == 'completed', second.get('failure')
        assert second['retry_context']['source_run_id'] == first['id']
        selected = client.get('/api/plans/'+second['selected_plan_id']).json()
        assert selected['quality']['change_impact']['source_plan_id'] == first['selected_plan_id']
        assert any(c['text'] == '就近用餐' for c in selected['validation']['acceptance'])
        assert not any(e['event_type'] == 'evidence.reused' for e in second['events'])


def test_runtime_harvests_repair_and_new_task_receives_context(monkeypatch, tmp_path):
    db = Store(tmp_path/'runtime.db')
    from backend.app.scheduler import Registry
    monkeypatch.setattr(main, 'store', db)
    monkeypatch.setattr(main.coordinator, 'store', db)
    monkeypatch.setattr(main.coordinator.scheduler, 'registry', Registry(db))
    calls = []
    async def model_json(instruction, data, **kwargs):
        if '提炼一条可复用' in instruction:
            assert data['resolved'] and data['validation']['semantic_review'] == 'pass'
            return {'title': '先核对接驳时长', 'cause_hypothesis': '活动之间的实际接驳超过可用时间',
                    'text': '先对照已查接驳路线计算可用时间，再重排可调整的游览活动。',
                    'applies_when': '存在固定交通边界和同日活动', 'avoid_when': '路线或时间尚未核实',
                    'keywords': ['接驳', '返程']}
        return {'status': 'pass', 'summary': '未发现语义矛盾', 'issues': [], 'checked': ['意图']}
    async def plan(req, evidence, version, previous=None, diagnostic=None):
        calls.append(diagnostic['repair_experiences'])
        value = fixture_plan(req, version, 'normal')
        if version == 1:
            value.activities[1].transfer_minutes = 1500
            value.activities[1].optional = False
        return value
    monkeypatch.setattr(main.model, 'json', model_json)
    monkeypatch.setattr(main.coordinator.supervisor, 'plan', plan)
    with TestClient(main.app) as client:
        # The runtime starts with an isolated database and the normal fixture gateway.
        from backend.tests.conftest import CONFIG
        db.put('tools', CONFIG[0])
        for index, budget in enumerate([300000, 310000, 320000]):
            sid = client.post('/api/sessions').json()['id']
            started = client.post(f'/api/sessions/{sid}/runs', json={
                'requirements': {**REQ, 'budget_cents': budget}, 'request_id': str(index)}).json()
            run = wait(client, started['id'])
            assert run['status'] == 'completed', run.get('failure')
        assert any(calls)
        report = client.get('/api/experiences').json()
        records = report['records']
        assert any(e['status'] == 'active' for e in records)
        learned = next(e for e in records if e.get('learned'))
        assert learned['status'] == 'trial' and learned['version'] == 1 and learned['versions']
        assert any(use['run_id'] == run['id'] for use in learned['usage'])
        assert any(entry['run_id'] == run['id'] and entry['outcome'] == 'resolved' for entry in report['journal'])
        assert '先核对接驳时长' in (tmp_path/'repair-experience.md').read_text(encoding='utf-8')
    db.db.close()


def test_runtime_uses_current_return_evidence_and_preserves_prior_day(monkeypatch):
    import importlib.util
    from pathlib import Path
    from backend.app.journey_time import normalize
    from backend.app.planning_solver import solve_itinerary

    path = Path(__file__).resolve().parents[2]/'scripts/replay-final-rail.py'
    spec = importlib.util.spec_from_file_location('rail_replay_for_runtime_test', path)
    replay = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(replay)
    original = replay.load_plan(replay.FIXTURE)
    req = original.requirements
    base = normalize(original, req)
    base = solve_itinerary(base, req, replay.synthetic_routes(base), deterministic_time_limit=4)
    assert base.computation['status'] in ('OPTIMAL', 'FEASIBLE')
    changed = base.model_copy(deep=True)
    back = next(j for j in changed.rail_journeys if j.recommended and j.direction == 'return')
    back.segments[0].departure -= timedelta(minutes=60)
    back.segments[0].arrival -= timedelta(minutes=60)
    source = {'plan': base.model_dump(mode='json')}
    from backend.app.continuation import refresh_return, preserved_slots
    refreshed = refresh_return(source, req, replay.build_evidence(changed))
    assert refreshed is not None
    from backend.app.contracts import Plan
    locks = preserved_slots(source, Plan.model_validate(refreshed), req)
    assert locks

    calls = []
    async def plan(req, evidence, version, previous=None, diagnostic=None):
        calls.append(version)
        return base.model_copy(deep=True, update={'version': version})

    use_changed = False
    async def gateway(assignment, requirements, emit):
        current = changed if use_changed else base
        journeys = [j.model_dump(mode='json') for j in current.rail_journeys]
        return Evidence(id=assignment['task_id']+('-new' if use_changed else '-old'),
                        source_type='simulated', provider='timetable-fixture', queried_at=now(),
                        values={'railway': {'journeys': journeys}} if assignment['capability'] == 'traffic' else {})

    async def routes(plan, *args):
        return replay.synthetic_routes(plan), replay.build_evidence(plan)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 11, 1, tzinfo=tz)

    monkeypatch.setattr(main, 'datetime', Clock)
    monkeypatch.setattr(main.coordinator.supervisor, 'plan', plan)
    monkeypatch.setattr(main.coordinator.scheduler.engine.gateway, 'execute', gateway)
    monkeypatch.setattr('backend.app.local_routes.travel_matrix', routes)
    async def enrich(*args):
        return []
    monkeypatch.setattr('backend.app.local_routes.enrich', enrich)
    with TestClient(main.app) as client:
        sid = client.post('/api/sessions').json()['id']
        first = client.post(f'/api/sessions/{sid}/runs', json={
            'requirements': req.model_dump(mode='json'), 'request_id': 'original-timetable'}).json()
        first = wait(client, first['id'])
        assert first['status'] == 'completed', first.get('failure')
        use_changed = True
        second = client.post(f'/api/sessions/{sid}/runs', json={
            'requirements': req.model_dump(mode='json'), 'request_id': 'changed-timetable'}).json()
        second = wait(client, second['id'])
        assert second['status'] == 'completed', second.get('failure')
        assert any(e['event_type'] == 'plan.local_repair_checked' for e in second['events'])
        result = client.get('/api/plans/'+second['selected_plan_id']).json()
        selected = next(j for j in result['plan']['rail_journeys'] if j['recommended'] and j['direction'] == 'return')
        assert selected['segments'][0]['departure'] == back.segments[0].departure.isoformat()
        assert result['quality']['change_impact']['preserved_ids']
        assert calls == [1]
