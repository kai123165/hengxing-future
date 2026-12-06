"""Compile confirmed requirements into traceable acceptance criteria."""
import re


def budget_allowance(req):
    rules = ' '.join(req.hard_constraints)
    strict = req.budget_policy == 'strict' or bool(re.search(r'不(?:能|得|可|允许)?超(?:过|出)?预算|预算(?:绝不|不能|不得)超|严格.*预算|预算.{0,4}(?:上限|最多|不超过)', rules))
    return 0 if strict else 40000


def compile_criteria(req):
    criteria = [
        {'id': 'requirements', 'kind': 'identity', 'text': '保留已确认的地点、日期、人数和房间数', 'level': 'hard', 'fields': ['origin', 'destination', 'departure', 'returning', 'people', 'rooms']},
        {'id': 'schedule', 'kind': 'schedule', 'text': '核对活动、真实交通、接驳与固定事项', 'level': 'hard', 'fields': []},
        {'id': 'budget', 'kind': 'budget', 'text': f'全程预算 {req.budget_cents / 100:g} 元', 'level': 'hard' if budget_allowance(req) == 0 else 'reference', 'fields': ['budget_cents', 'budget_policy']},
    ]
    for level, rules in [('hard', req.hard_constraints), ('preference', req.preferences)]:
        for text in rules:
            kind = 'semantic'
            target = None
            visit = re.search(r'(?<!不)(?:必去|必须去|一定要去)\s*[：:]?\s*([^，,。；;\n]{2,40})', text)
            walking = re.search(r'步行.{0,6}(?:不超过|最多|上限|不多于)\s*(\d+)\s*分钟', text)
            if visit:
                kind, target = 'visit', visit.group(1).strip()
            elif walking:
                kind, target = 'walking', int(walking.group(1))
            elif re.search(r'不(?:要|想|能)?(?:爬山|登山)|禁止登山', text):
                kind = 'no_climb'
            criteria.append({'id': f'rule-{len(criteria)}', 'kind': kind, 'text': text, 'level': level, 'target': target, 'fields': ['hard_constraints' if level == 'hard' else 'preferences']})
    return criteria


def evaluate(plan, req, report):
    results = []
    failures = [i for i in report['issues'] if i['status'] == 'fail']
    semantic = report.get('semantic_review', {})
    preferences = {check['criterion_id']: check for check in semantic.get('preference_checks', [])}
    activity_ids = {activity.id for activity in plan.activities}
    for criterion in compile_criteria(req):
        kind = criterion['kind']
        matches = []
        status = 'pass'
        if kind == 'identity':
            matches = [i for i in failures if i['code'] == 'CONSTRAINT_CHANGED']
        elif kind == 'schedule':
            matches = [i for i in failures if i['code'].startswith(('SCHEDULE_', 'RAIL_', 'DRIVING_', 'TIME_', 'TRANSFER_', 'REPAIR_FIXED'))]
            if any(i['status'] == 'unknown' and i['code'].startswith(('SCHEDULE_', 'TRANSFER_')) for i in report['issues']):
                status = 'unknown'
        elif kind == 'budget':
            matches = [i for i in failures if i['code'].startswith(('BUDGET_', 'COST_', 'REPAIR_PRICE', 'REPAIR_COST'))]
            if any(c.unit_cents is None or c.reliability != 'real' for c in plan.costs) or any(i['code'] in ('COST_MISSING','RENTAL_COST_UNKNOWN') for i in report['issues']):
                status = 'unknown'
        elif kind == 'visit':
            if not any(criterion['target'] in a.title or criterion['target'] in a.location for a in plan.activities):
                matches = [{'code': 'INTENT_VISIT_MISSING', 'detail': '尚未安排已明确要求的地点'}]
        elif kind == 'walking':
            for a in plan.activities:
                if a.travel_mode == 'walking':
                    if a.transfer_minutes is None:
                        status = 'unknown'
                    elif a.transfer_minutes > criterion['target']:
                        matches.append({'code': 'INTENT_WALK_LIMIT', 'detail': f'「{a.title}」步行接驳超过明确的分钟上限', 'activity_id': a.id})
        elif kind == 'no_climb':
            matches = [i for i in failures if i['code'] == 'PREFERENCE_VIOLATION' and '登山' in i['detail']]
        elif criterion['level'] == 'preference':
            check = preferences.get(criterion['id'])
            status = 'unknown'
            if check and set(check['activity_ids']) <= activity_ids:
                if check['status'] != 'pass' or check['activity_ids']:
                    status = check['status']
                    results.append({**criterion, 'status': status, 'findings': [{'detail': check['detail']}]})
                    continue
        else:
            matches = [i for i in failures if i['code'].startswith('SEMANTIC_')]
            status = 'pass' if semantic.get('status') == 'pass' else 'unknown'
        if matches:
            status = 'fail'
        results.append({**criterion, 'status': status, 'findings': matches})
    return results


def attach(plan, req, report):
    results = evaluate(plan, req, report)
    additional = []
    existing = {i['code'] for i in report['issues']}
    for result in results:
        if result['status'] != 'fail':
            continue
        for finding in result['findings']:
            if finding['code'] not in existing:
                additional.append({**finding, 'status': 'fail', 'subject_id': result['id']})
    return {**report, 'acceptance': results, 'issues': [*report['issues'], *additional],
            'status': 'fail' if additional else report['status']}


def delivery_status(record):
    report = record['validation']
    semantic = report.get('semantic_review', {})
    if record['status'] in ('partial_draft', 'estimated_draft') or report['status'] == 'unknown':
        return 'draft'
    if report['status'] == 'fail':
        return 'blocked'
    if semantic.get('status') != 'pass' or any(c['status'] != 'pass' for c in report.get('acceptance', [])):
        return 'review_pending'
    return 'verified'
