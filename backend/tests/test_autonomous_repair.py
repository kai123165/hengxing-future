from datetime import datetime,timedelta
from types import SimpleNamespace
import pytest
from fastapi.testclient import TestClient
from backend.app import main
from backend.app.contracts import Requirements, Evidence
from backend.app.supervisor import Supervisor
from backend.app.repair import apply_activity_patch
from backend.tests.fixtures import fixture_plan
from backend.tests.test_core import REQ, wait


def start(client, request_id):
    sid = client.post('/api/sessions').json()['id']
    run = client.post(f'/api/sessions/{sid}/runs', json={'requirements': REQ, 'request_id': request_id}).json()
    return sid, wait(client, run['id'])


def test_agent_fixes_route_buffer_before_asking_user(monkeypatch):
    calls = []
    class Model:
        async def json(self, prompt, data, **kwargs):
            calls.append(data)
            if not data['previous']:
                return fixture_plan(Requirements(**data['requirements']), data['version'], 'normal').model_dump(mode='json')
            target = next(t for t in data['diagnostic']['repair_targets'] if t['code'] == 'TRANSFER_BUFFER_SHORT')
            assert '缺少 25 分钟' in target['reason']
            activity = next(a for a in data['previous']['activities'] if a['id'] == target['timing']['predecessor_id'])
            return {'activity_updates': [{'id': activity['id'], 'end': (datetime.fromisoformat(activity['end'])-timedelta(minutes=25)).isoformat()}]}
    # Real route durations are applied AFTER model planning; repairs must use them.
    async def route(plan, *args):
        plan.activities[1].transfer_minutes = 125
        plan.activities[1].fixed_time = True
        return []
    monkeypatch.setattr(main.coordinator.supervisor, 'plan', Supervisor(Model()).plan)
    monkeypatch.setattr('backend.app.local_routes.enrich', route)
    with TestClient(main.app) as c:
        sid, run = start(c, 'autonomous-time')
        assert run['status'] == 'completed' and len(calls) == 1
        assert not run.get('question')
        assert not any(m.get('kind') == 'negotiation' for m in c.get(f'/api/sessions/{sid}').json()['messages'])
        latest = max(run['plans'], key=lambda p: p['plan']['version'])
        assert latest['validation']['status'] != 'fail'
        assert latest['plan']['requirements'] == run['requirements']
        assert latest['plan']['activities'][1]['start'].endswith('13:00:00+08:00')
        before,after=latest['plan']['activities'][:2]
        assert datetime.fromisoformat(before['end'])+timedelta(minutes=145)<=datetime.fromisoformat(after['start'])
        assert latest['plan']['computation']['status'] in ('OPTIMAL','FEASIBLE')


def test_repeated_local_failure_triggers_full_replan_without_user_changes(monkeypatch):
    calls = []
    async def plan(req, evidence, version, previous=None, diagnostic=None):
        calls.append((previous, diagnostic))
        result = fixture_plan(req, version, 'normal')
        if version < 4:
            result.activities[1].transfer_minutes = 1500
            result.activities[1].optional = False
        return result
    monkeypatch.setattr(main.coordinator.supervisor, 'plan', plan)
    with TestClient(main.app) as c:
        sid, run = start(c, 'autonomous-replan')
        assert run['status'] == 'completed' and len(calls) == 4
        assert calls[1][0] and calls[2][0] is None and calls[3][0] is None
        assert len(calls[3][1]['attempts']) == 3
        assert any(t['code']=='SCHEDULE_INFEASIBLE' for t in calls[3][1]['repair_targets'])
        assert [e['repair_strategy'] for e in run['events'] if e['event_type'] == 'repair.started'] == ['patch', 'replan', 'replan']
        assert any(e['event_type']=='repair.repeated' for e in run['events'])
        for record in run['plans']:
            assert record['plan']['requirements'] == run['requirements']
        assert not any(m.get('kind') == 'negotiation' for m in c.get(f'/api/sessions/{sid}').json()['messages'])


@pytest.mark.asyncio
async def test_repair_can_replace_unworkable_activity_and_keep_consistent_sections():
    req = Requirements(**REQ)
    old = fixture_plan(req, 1, 'normal').model_dump(mode='json')
    replacement = {**old['activities'][1], 'id': 'nearby-indoor', 'title': '住宿处室内休息', 'location': '住宿处', 'weather_exposure': 'indoor'}
    class Model:
        async def json(self, *args, **kwargs):
            return {'activity_removals': [old['activities'][1]['id']], 'activity_additions': [replacement],
                'sections': {'weather_strategy': '取消海岸散步，改为住宿处休息。', 'summary': '保留原条件，减少折返。'}}
    plan = await Supervisor(Model()).plan(req, [], 2, old, {'issues': []})
    assert old['activities'][1]['id'] not in {a.id for a in plan.activities}
    assert any(a.id == 'nearby-indoor' and a.weather_exposure == 'indoor' for a in plan.activities)
    assert '住宿处休息' in plan.weather_strategy
    assert plan.requirements == req


@pytest.mark.parametrize('patch', [
    {'activity_removals': ['train']},
    {'activity_updates': [{'id': 'train', 'start': '2030-01-01T12:00:00+08:00'}]},
    {'activity_updates': [{'id': 'train', 'rail_segment_id': None}]},
])
def test_local_repair_cannot_remove_or_retime_verified_train(patch):
    old = {'activities': [{'id': 'train', 'rail_segment_id': 'verified-leg', 'start': '2030-01-01T08:00:00+08:00', 'end': '2030-01-01T09:00:00+08:00'}]}
    with pytest.raises(ValueError, match='真实列车'):
        apply_activity_patch(old, patch)


def test_agent_can_correct_wrong_model_timetable_and_remove_duplicate_train():
    leg = SimpleNamespace(departure=datetime.fromisoformat('2030-01-01T08:00:00+08:00'), arrival=datetime.fromisoformat('2030-01-01T09:00:00+08:00'))
    train = {'id': 'train', 'rail_segment_id': 'verified-leg', 'start': leg.departure.isoformat(), 'end': leg.arrival.isoformat()}
    wrong = {**train, 'start': '2030-01-01T07:00:00+08:00'}
    repaired = apply_activity_patch({'activities': [wrong]}, {'activity_updates': [{'id': 'train', 'start': train['start']}]}, {'verified-leg': leg})
    assert repaired == [train]
    deduplicated = apply_activity_patch({'activities': [train, {**train, 'id': 'duplicate'}]}, {'activity_removals': ['duplicate']}, {'verified-leg': leg})
    assert deduplicated == [train]


@pytest.mark.asyncio
async def test_invalid_patch_gets_one_correction_before_failing():
    req = Requirements(**REQ)
    old = fixture_plan(req, 1, 'normal').model_dump(mode='json')
    class Model:
        calls = 0
        async def json(self, prompt, data, **kwargs):
            self.calls += 1
            if self.calls == 1:
                return {'activity_removals': ['missing-activity']}
            assert '不存在' in data['patch_errors']
            return {'activity_updates': [{'id': old['activities'][0]['id'], 'title': '调整后的首项活动'}]}
    model = Model()
    plan = await Supervisor(model).plan(req, [], 2, old, {'issues': []})
    assert model.calls == 2 and plan.activities[0].title == '调整后的首项活动'


def test_extreme_weather_still_requires_user_decision(monkeypatch):
    from backend.tests.test_weather_risk import alert, REQ as weather_req
    calls = []
    async def execute(assignment, req, emit):
        return Evidence.model_validate(alert('extreme') if assignment['capability'] == 'weather' else {
            'id': assignment['task_id'], 'provider': 'test', 'source_type': 'simulated', 'queried_at': weather_req['departure']+'T00:00:00+08:00'})
    async def plan(req, evidence, version, previous=None, diagnostic=None):
        calls.append(version)
        return fixture_plan(req, version, 'normal')
    monkeypatch.setattr(main.coordinator.scheduler.engine.gateway, 'execute', execute)
    monkeypatch.setattr(main.coordinator.supervisor, 'plan', plan)
    with TestClient(main.app) as c:
        sid = c.post('/api/sessions').json()['id']
        run = c.post(f'/api/sessions/{sid}/runs', json={'requirements': weather_req, 'request_id': 'extreme-no-auto-change'}).json()
        run = wait(c, run['id'])
        assert run['status'] == 'waiting_user' and calls == [1]
        assert any(i['code'] == 'WEATHER_EXTREME_ALERT' for i in run['question']['conflicts'])
