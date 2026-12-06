"""Retain adopted, independently checked route corrections as experience candidates."""
import json
import math

from .contracts import Plan
from .experience import case_signature
from .local_routes import route_minutes
from .store import now


ORIGIN = 'route_preflight'
CODE = 'PREFLIGHT_TRANSFER_LONG'
METHOD = dict(
    title='长接驳先比较替代交通，再复核实际衔接',
    text='原接驳过长时，比较相同起终点的本次路线证据，选择符合用户交通要求的替代方式；同步接驳耗时、活动时段和费用说明，再复核最终行程。查到候选不代表已经采用，费用未知仍须单列。',
    cause_hypothesis='原交通方式的查询耗时超过前置检查范围，需要结合活动窗口比较其他交通方式。该判断只针对记录中的接驳。',
    applies_when='同一起终点存在过长步行或超出原活动窗口的接驳，且已有更短的替代路线证据。',
    avoid_when='替代路线未被实际采用、端点改变、耗时或来源未核实，或替代方式违背用户要求时，不套用此方法。',
    keywords='接驳 步行 时间 返程 公交 地铁 打车 替代 路线',
)
TOOLS = {'walking': 'maps_direction_walking', 'driving': 'maps_direction_driving',
         'transit': 'maps_direction_transit_integrated'}


def evidence_for_run(store, run_id):
    with store.lock:
        rows = store.db.execute(
            "SELECT data FROM records WHERE kind='evidence' AND json_extract(data,'$.run_id')=?", (run_id,)
        ).fetchall()
    return [json.loads(row[0]) for row in rows]


def _number(value):
    return isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value)


def _route(evidence, mode):
    if not evidence or evidence.get('source_type') not in ('real', 'simulated'):
        return None
    values = evidence.get('values', {})
    result = values.get('result', {})
    if values.get('tool') != TOOLS.get(mode) or result.get('isError'):
        return None
    data = result.get('structuredContent')
    if not data:
        for block in result.get('content') or []:
            if block.get('type') == 'text':
                try:
                    data = json.loads(block.get('text', ''))
                    break
                except (ValueError, TypeError):
                    continue
    minutes = route_minutes(data)
    args = values.get('arguments', {})
    if minutes is None or not args.get('origin') or not args.get('destination'):
        return None
    return args['origin'], args['destination'], minutes


def _problem(snapshot):
    minutes = snapshot.get('current_minutes')
    available = snapshot.get('available_minutes')
    if not _number(minutes) or minutes <= 0:
        return None
    if snapshot.get('current_mode') == 'walking' and minutes > 30:
        return 'walking'
    if _number(available) and available >= 0 and minutes > available:
        return 'window'
    return None


def inspect(record, evidence, *, ready=True):
    """A proposal, removed activity or unrelated route is never an adopted correction."""
    evidence = [item if isinstance(item, dict) else item.model_dump(mode='json') for item in evidence]
    by_id = {item['id']: item for item in evidence}
    plan = Plan.model_validate(record['plan']) if record else None
    report = record.get('validation', {}) if record else {}
    activities = {item.id: item for item in plan.activities} if plan else {}
    from .loop import issue_snapshots
    issues = issue_snapshots(report, record['plan']) if record else []
    attempts = []
    seen = set()
    for meta in evidence:
        snapshot = meta.get('values', {}).get('route_alternatives')
        if not snapshot:
            continue
        activity = activities.get(snapshot.get('activity_id'))
        problem = _problem(snapshot)
        adopted = None
        if (ready and problem and activity and report.get('status') in ('pass', 'unknown')
            and report.get('semantic_review', {}).get('status') != 'fail'
            and plan.computation.get('status') in ('OPTIMAL', 'FEASIBLE')
            and activity.transfer_reliability == 'real'
            and activity.origin_location == snapshot.get('from')
            and activity.destination_location == snapshot.get('to')
            and not any(issue['status'] in ('fail', 'unknown') and activity.id in issue['subject'].split('|')
                        and issue['code'].startswith(('TRANSFER_', 'SCHEDULE_', 'TIME_', 'INTENT_')) for issue in issues)):
            for option in snapshot.get('options', []):
                selected = by_id.get(option.get('evidence_id'))
                route = _route(selected, option.get('travel_mode'))
                if (not route or option['evidence_id'] not in activity.evidence_ids
                    or activity.travel_mode != option.get('travel_mode')
                    or activity.travel_mode == snapshot.get('current_mode')
                    or activity.transfer_minutes != option.get('minutes') or route[2] != option.get('minutes')
                    or route[2] >= snapshot['current_minutes']
                    or activity.travel_mode == 'walking' and route[2] > 30):
                    continue
                if not any(arc.get('to_id') == activity.id and arc.get('mode') == activity.travel_mode
                           and arc.get('minutes') == route[2] and arc.get('reliability') == 'real'
                           and option['evidence_id'] in arc.get('evidence_ids', [])
                           and arc.get('origin') == snapshot['from'] and arc.get('destination') == snapshot['to']
                           for arc in plan.computation.get('routes', [])):
                    continue
                original = by_id.get(snapshot.get('current_evidence_id'))
                originals = [original] if original else ([] if snapshot.get('current_evidence_id') else evidence)
                original = next((item for item in originals if _route(item, snapshot.get('current_mode')) ==
                                 (route[0], route[1], snapshot['current_minutes'])), None)
                if not original or len({meta['source_type'], original['source_type'], selected['source_type']}) != 1:
                    continue
                if snapshot.get('origin_point', route[0]) != route[0] or snapshot.get('destination_point', route[1]) != route[1]:
                    continue
                # A missing price is retained; a former mode's known fare is not transferable.
                rules = ' '.join([*plan.requirements.preferences, *plan.requirements.hard_constraints])
                if (activity.travel_mode == 'driving' and any(word in rules for word in ('不打车', '不坐出租', '不乘出租', '只乘公交', '全程公共交通'))
                    or activity.travel_mode == 'transit' and any(word in rules for word in ('不坐公交', '不坐地铁', '不乘公共交通'))):
                    continue
                adopted = dict(activity_id=activity.id, from_location=snapshot['from'], to_location=snapshot['to'],
                    problem_kind=problem, original_mode=snapshot['current_mode'], original_minutes=snapshot['current_minutes'],
                    available_minutes=snapshot.get('available_minutes'), original_evidence_id=original['id'],
                    selected_mode=activity.travel_mode, selected_minutes=route[2], selected_evidence_id=selected['id'],
                    observation_evidence_id=meta['id'], data_scope=meta['source_type'],
                    route_check='pass', plan_check=report['status'],
                    semantic_check=report.get('semantic_review', {}).get('status', 'unknown'),
                    fare_status='unknown')
                break
        key = (snapshot.get('activity_id'), meta['id'])
        if key not in seen:
            seen.add(key)
            attempts.append(dict(observation_evidence_id=meta['id'], activity_id=snapshot.get('activity_id'), problem_kind=problem,
                from_location=snapshot.get('from'), to_location=snapshot.get('to'),
                original_mode=snapshot.get('current_mode'), original_minutes=snapshot.get('current_minutes'),
                verified=bool(adopted), correction=adopted))
    return attempts


def capture(store, run):
    """Called after final selection; does not run models, alter plans or enable a method."""
    evidence = evidence_for_run(store, run['id'])
    selected = run.get('selected_plan_id')
    record = store.get('plans', selected) if selected else None
    if record and record['run_id'] != run['id']:
        return [], []
    attempts = inspect(record, evidence, ready=run['status'] == 'completed')
    if not attempts:
        return [], []
    groups = {}
    for attempt in attempts:
        correction = attempt['correction']
        if correction:
            groups.setdefault(correction['data_scope'], []).append(correction)
    added = []
    from .contracts import Requirements
    with store.lock:
        for data_scope, corrections in groups.items():
            req = Requirements.model_validate(record['plan']['requirements'])
            key = f'preflight:schedule:{req.transport_mode}:{data_scope}:v1'
            try:
                lesson = store.get('experiences', key)
            except KeyError:
                lesson = dict(id=key, family='schedule', transport_mode=req.transport_mode, data_scope=data_scope,
                    origin=ORIGIN, version=1, revision=1, status='candidate', created_at=now(), resolved_codes=[CODE], **METHOD)
                store.put('experiences', lesson)
                store.put('experience_versions', {**lesson, 'id': key+':v1', 'experience_id': key})
            case_id = f"{run['id']}:{key}:v1"
            try:
                store.get('experience_cases', case_id)
            except KeyError:
                added.append(lesson)
            store.put('experience_cases', dict(id=case_id, run_id=run['id'], session_id=run['session_id'],
                experience_id=key, experience_version=1, plan_id=selected, origin=ORIGIN,
                signature=case_signature(req), initial_issues=[], resolved_codes=[CODE], repair_rounds=0,
                strategies=['比较同端点路线', '采用有证据的替代交通', '复核最终行程'],
                preflight_corrections=corrections, created_at=now()))
        store.put('preflight_repairs', dict(id=run['id'], plan_id=selected, run_id=run['id'],
            checked_at=now(), attempts=attempts, verified_count=sum(item['verified'] for item in attempts)))
    return added, attempts


def source_passes(store, source, record, report, evidence):
    """Recheck actual route adoption instead of pretending a v1/v2 repair occurred."""
    saved = source.get('preflight_corrections', [])
    current = inspect({**record, 'validation': report}, evidence)
    actual = [item['correction'] for item in current if item['verified']]
    fields = ('activity_id', 'original_evidence_id', 'selected_evidence_id', 'observation_evidence_id',
              'original_mode', 'selected_mode', 'original_minutes', 'selected_minutes')
    return bool(saved) and all(any(all(a.get(key) == row.get(key) for key in fields) for a in actual) for row in saved)
