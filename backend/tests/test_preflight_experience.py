import json

import pytest

from backend.app.contracts import Evidence, Requirements
from backend.app.experience import retrieve, validate_and_activate
from backend.app.loop import loop_record
from backend.app.preflight_experience import capture, evidence_for_run
from backend.app.repair_memory import save_journal
from backend.app.semantic_review import merge
from backend.app.store import Store, now
from backend.app.validator import validate
from backend.tests.fixtures import fixture_plan
from backend.tests.test_core import REQ


def route_case(db, name='one', *, budget=300000, semantic='warn'):
    req = Requirements(**{**REQ, 'budget_cents': budget})
    plan = fixture_plan(req, 1, 'normal')
    activity = plan.activities[1]
    activity.location = activity.destination_location = '目的景点'
    activity.origin_location = '上一站'
    activity.travel_mode = 'transit'
    activity.transfer_minutes = 12
    activity.transfer_reliability = 'real'
    activity.evidence_ids = [name+'-original', name+'-selected']
    plan.computation = {'status': 'FEASIBLE', 'routes': [{'from_id': plan.activities[0].id, 'to_id': activity.id,
        'mode': 'transit', 'minutes': 12, 'reliability': 'real', 'evidence_ids': [name+'-selected'],
        'origin': '上一站', 'destination': '目的景点'}]}
    evidence = []
    for suffix, tool, minutes in [('original', 'walking', 80), ('selected', 'transit_integrated', 12)]:
        evidence.append(Evidence(id=name+'-'+suffix, source_type='simulated', provider='test fixture', queried_at=now(),
            values={'tool': 'maps_direction_'+tool, 'arguments': {'origin': '120,36', 'destination': '121,36'},
                    'result': {'structuredContent': {'paths': [{'duration': str(minutes*60)}]}}}))
    evidence.append(Evidence(id=name+'-observation', source_type='simulated', provider='test fixture', queried_at=now(),
        values={'route_alternatives': {'activity_id': activity.id, 'from': '上一站', 'to': '目的景点',
            'current_mode': 'walking', 'current_minutes': 80, 'current_evidence_id': name+'-original',
            'available_minutes': 45, 'origin_point': '120,36', 'destination_point': '121,36',
            'options': [{'travel_mode': 'transit', 'minutes': 12, 'evidence_id': name+'-selected'}]}}))
    report = merge(validate(plan, req, evidence), {'status': semantic, 'summary': '测试语义结果', 'issues': []})
    assert report['status'] != 'fail', report['issues']
    run = {'id': name, 'session_id': 'session-'+name, 'status': 'completed', 'selected_plan_id': 'plan-'+name,
           'requirements': req.model_dump(mode='json')}
    record = {'id': 'plan-'+name, 'run_id': name, 'session_id': run['session_id'], 'status': 'estimated_draft',
              'plan': plan.model_dump(mode='json'), 'validation': report}
    db.put('runs', run)
    db.put('plans', record)
    for item in evidence:
        db.put('evidence', {**item.model_dump(mode='json'), 'run_id': name})
    return run, record, req


def test_first_version_route_correction_becomes_only_a_candidate_and_is_idempotent(tmp_path):
    db = Store(tmp_path/'candidate.sqlite3')
    run, record, req = route_case(db)
    lessons, attempts = capture(db, run)
    assert len(lessons) == 1 and len(attempts) == 1 and attempts[0]['verified']
    lesson = lessons[0]
    assert lesson['status'] == 'candidate' and lesson['data_scope'] == 'simulated'
    assert retrieve(db, req, data_scope='simulated') == []
    source = db.list('experience_cases')[0]
    assert source['repair_rounds'] == 0 and source['initial_issues'] == []
    change = source['preflight_corrections'][0]
    assert (change['original_minutes'], change['selected_minutes']) == (80, 12)
    assert change['route_check'] == 'pass' and change['semantic_check'] == 'warn'
    assert capture(db, run)[0] == []
    assert len(db.list('experience_cases')) == len(db.list('experience_versions')) == 1
    assert db.get('plans', record['id']) == record
    assert db.list('experience_usage') == []
    db.db.close()


@pytest.mark.parametrize('mutation', [
    'not_selected', 'new_endpoints', 'missing_selected_evidence', 'missing_original_evidence',
    'wrong_raw_duration', 'not_bound_to_activity', 'unknown_transfer', 'failed_report',
    'semantic_failure', 'unknown_schedule', 'removed_activity', 'mixed_source_scope', 'cancelled', 'no_adopted_arc',
])
def test_proposals_and_unverified_changes_do_not_become_experience(tmp_path, mutation):
    db = Store(tmp_path/(mutation+'.sqlite3'))
    run, record, _ = route_case(db)
    activity = record['plan']['activities'][1]
    if mutation == 'not_selected': activity.update(travel_mode='walking', transfer_minutes=80)
    elif mutation == 'new_endpoints': activity['origin_location'] = '另一站'
    elif mutation == 'missing_selected_evidence': db.delete('evidence', 'one-selected')
    elif mutation == 'missing_original_evidence': db.delete('evidence', 'one-original')
    elif mutation == 'wrong_raw_duration':
        item = db.get('evidence', 'one-selected')
        item['values']['result']['structuredContent']['paths'][0]['duration'] = '3000'
        db.put('evidence', item)
    elif mutation == 'not_bound_to_activity': activity['evidence_ids'] = ['one-original']
    elif mutation == 'unknown_transfer': activity['transfer_reliability'] = 'unknown'
    elif mutation == 'failed_report': record['validation']['status'] = 'fail'
    elif mutation == 'semantic_failure': record['validation']['semantic_review']['status'] = 'fail'
    elif mutation == 'unknown_schedule':
        record['validation']['issues'].append({'code': 'TRANSFER_UNKNOWN', 'status': 'unknown', 'detail': activity['id']})
    elif mutation == 'removed_activity': record['plan']['activities'].pop(1)
    elif mutation == 'mixed_source_scope':
        item = db.get('evidence', 'one-selected');item['source_type'] = 'real';db.put('evidence', item)
    elif mutation == 'cancelled': run['status'] = 'cancelled'
    elif mutation == 'no_adopted_arc': record['plan']['computation']['routes'] = []
    db.put('plans', record)
    assert capture(db, run)[0] == []
    assert db.list('experiences') == [] and db.list('experience_cases') == []
    assert not db.get('preflight_repairs', run['id'])['verified_count']
    db.db.close()


def test_activation_keeps_semantic_review_and_two_distinct_source_requirements(tmp_path):
    db = Store(tmp_path/'activation.sqlite3')
    run, _, _ = route_case(db, semantic='pass')
    lesson = capture(db, run)[0][0]
    first = validate_and_activate(db, lesson['id'], lesson['revision'])
    assert not first['validation']['passed']
    second, record, req = route_case(db, 'two', budget=310000, semantic='warn')
    capture(db, second)
    result = validate_and_activate(db, lesson['id'], first['experience']['revision'])
    assert not result['validation']['passed'] and result['experience']['status'] == 'candidate'
    record['validation']['semantic_review']['status'] = 'pass'
    db.put('plans', record)
    result = validate_and_activate(db, lesson['id'], result['experience']['revision'])
    assert result['validation']['passed'] and result['experience']['status'] == 'active'
    assert retrieve(db, req, data_scope='simulated')
    assert retrieve(db, req, data_scope='real') == []
    item = db.get('evidence', 'two-selected')
    item['values']['arguments']['origin'] = '122,36'
    db.put('evidence', item)
    result = validate_and_activate(db, lesson['id'], result['experience']['revision'])
    assert not result['validation']['passed'] and result['experience']['status'] == 'candidate'
    db.db.close()


def test_preflight_attempts_are_visible_in_journal_and_local_document(tmp_path):
    db = Store(tmp_path/'journal.sqlite3')
    run, record, req = route_case(db)
    capture(db, run)
    plan = type(fixture_plan(req, 1, 'normal')).model_validate(record['plan'])
    history = [loop_record(plan, record['validation'], None, None, '生成首版')]
    save_journal(db, run, history)
    journal = db.get('repair_journal', run['id'])
    assert journal['outcome'] == 'preflight_recorded'
    assert journal['preflight_checks'][0]['verified']
    text = (tmp_path/'repair-experience.md').read_text(encoding='utf-8')
    assert '实际采用 transit 12 分钟' in text and '语义状态 warn' in text
    assert '提供给后续模型 0 次' in text
    assert len(evidence_for_run(db, run['id'])) == 3
    db.db.close()


def test_completed_runtime_captures_adopted_route_before_any_versioned_repair(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from backend.app import local_routes, main
    from backend.app.scheduler import Registry
    from backend.tests.conftest import CONFIG
    from backend.tests.test_core import wait

    db = Store(tmp_path/'runtime.sqlite3')
    monkeypatch.setattr(main, 'store', db)
    monkeypatch.setattr(main.coordinator, 'store', db)
    monkeypatch.setattr(main.coordinator.scheduler, 'registry', Registry(db))
    db.put('tools', CONFIG[0])
    seed = Store(tmp_path/'query-fixture.sqlite3')
    route_case(seed)
    fixtures = [Evidence.model_validate(item) for item in evidence_for_run(seed, 'one')]

    async def enrich(plan, configs, gateway, emit, cache):
        # Substitute only the selected route-query result; coordinator, solve and validation run normally.
        plan.activities[0].location = '上一站'
        activity = next(a for a in plan.activities if a.id == 'd0-1')
        activity.location = activity.destination_location = '目的景点'
        activity.origin_location = '上一站'
        activity.travel_mode = 'transit'
        activity.transfer_minutes = 12
        activity.transfer_reliability = 'real'
        activity.evidence_ids = ['one-original', 'one-selected']
        emit('repair.alternatives_found', 'traffic', 'success', '测试来源：已查询替代路线',
             activity_id=activity.id, preflight_evidence_id='one-observation')
        return [item.model_copy(deep=True) for item in fixtures]

    async def matrix(*args, **kwargs): return [], []
    async def semantic(*args, **kwargs):
        return {'status': 'warn', 'summary': '其他说明仍待核实', 'issues': [], 'checked': []}

    monkeypatch.setattr(local_routes, 'enrich', enrich)
    monkeypatch.setattr(local_routes, 'travel_matrix', matrix)
    monkeypatch.setattr(main.model, 'json', semantic)
    with TestClient(main.app) as client:
        sid = client.post('/api/sessions').json()['id']
        started = client.post(f'/api/sessions/{sid}/runs', json={
            'requirements': {**REQ, 'budget_cents': 300000}, 'request_id': 'preflight-first-version'}).json()
        run = wait(client, started['id'])
        assert run['status'] == 'completed', run.get('failure')
        records = client.get('/api/experiences').json()
        lesson = next(row for row in records['records'] if row.get('origin') == 'route_preflight')
        assert lesson['status'] == 'candidate' and lesson['usage'] == []
        assert lesson['source_cases'][0]['run_id'] == run['id']
        assert lesson['source_cases'][0]['repair_rounds'] == 0
        assert lesson['source_cases'][0]['plan_id'] == run['selected_plan_id']
        assert run['quality_metrics']['repair_summary']['rounds'] == 0
        assert any(e['event_type'] == 'experience.candidate_saved' for e in run['events'])
        assert records['journal'][0]['preflight_checks'][0]['verified']
    seed.db.close()
    db.db.close()
