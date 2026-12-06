"""Failure-driven evolution: freeze repeated failure patterns and run the paired chain."""
from collections import Counter, OrderedDict, defaultdict

from .contracts import Requirements
from .evolution import active_policy, freeze_case
from .experience import case_signature, scope
from .store import now, uid

EVOLVABLE_PREFIXES = ('PLAN_', 'SCHEDULE_', 'RAIL_', 'DRIVING_')
EVOLVABLE_CODES = ('TIME_OVERLAP', 'TRANSFER_BUFFER_SHORT')
TERMINAL_RUNS = ('completed', 'failed', 'waiting_user', 'cancelled')


def evolvable(code):
    return bool(code) and (code.startswith(EVOLVABLE_PREFIXES) or code in EVOLVABLE_CODES)


def failure_patterns(store, threshold=2):
    runs = [run for run in store.list('runs')
            if run.get('status') == 'failed' and evolvable((run.get('failure') or {}).get('code'))]
    planned = Counter(record['run_id'] for record in store.list('plans'))
    result = []
    for code, count in Counter(run['failure']['code'] for run in runs).most_common():
        ids = [run['id'] for run in runs if run['failure']['code'] == code and planned[run['id']]]
        if len(ids) >= threshold:
            result.append(dict(code=code, failed_runs=count, with_plan=len(ids), run_ids=ids))
    return result


def _indexes(store):
    plans, evidence = defaultdict(list), defaultdict(list)
    for record in store.list('plans'):
        plans[record['run_id']].append(record)
    for item in store.list('evidence'):
        if item.get('run_id'):
            evidence[item['run_id']].append(item)
    return plans, evidence


def _profile(store, run_id, plans=None, evidence=None):
    records = plans[run_id] if plans is not None else [record for record in store.list('plans') if record['run_id'] == run_id]
    if not records:
        return None
    record = max(records, key=lambda item: item['plan']['version'])
    items = evidence[run_id] if evidence is not None else [item for item in store.list('evidence') if item.get('run_id') == run_id]
    requirements = Requirements.model_validate(record['plan']['requirements'])
    return dict(run_id=run_id, plan_id=record['id'],
                transport_mode=requirements.transport_mode, data_scope=scope(items),
                signature=case_signature(requirements))


def _case_index(store):
    index = {}
    for case in store.list('evolution_cases'):
        index.setdefault(case['signature'], []).append(case)
    return index


def _development(store, profiles, max_development, index, skipped):
    selected, signatures = [], set()
    for profile in profiles:
        if len(selected) >= max_development:
            break
        signature = profile['signature']
        if signature in signatures:
            continue
        existing = index.get(signature, [])
        if any(case['split'] != 'development' for case in existing):
            skipped.append(dict(run_id=profile['run_id'], reason='相同出行条件已用于留出案例'))
            continue
        reusable = next((case for case in existing if case['split'] == 'development'
                         and case['transport_mode'] == profile['transport_mode']
                         and case['data_scope'] == profile['data_scope']), None)
        selected.append(dict(run_id=profile['run_id'], plan_id=profile['plan_id'], signature=signature,
                             transport_mode=profile['transport_mode'], data_scope=profile['data_scope'],
                             case_id=reusable['id'] if reusable else None))
        signatures.add(signature)
    return selected


def _holdouts(store, mode, data_scope, blocked, index, plans, evidence, needed=2):
    selected, signatures = [], set()
    for case in store.list('evolution_cases'):
        if len(selected) >= needed:
            break
        if case['split'] != 'holdout' or case['transport_mode'] != mode or case['data_scope'] != data_scope:
            continue
        signature = case['signature']
        if signature in blocked or signature in signatures:
            continue
        selected.append(dict(run_id=case['run_id'], plan_id=case['plan_id'], signature=signature,
                             transport_mode=mode, data_scope=data_scope, case_id=case['id']))
        signatures.add(signature)
    used = {case['run_id'] for case in store.list('evolution_cases')}
    for run in store.list('runs'):
        if len(selected) >= needed:
            break
        if run['id'] in used or run.get('status') not in TERMINAL_RUNS:
            continue
        profile = _profile(store, run['id'], plans, evidence)
        if profile is None or profile['transport_mode'] != mode or profile['data_scope'] != data_scope:
            continue
        signature = profile['signature']
        if signature in blocked or signature in signatures:
            continue
        existing = index.get(signature, [])
        if any(case['split'] != 'holdout' for case in existing):
            continue
        reusable = next((case for case in existing if case['split'] == 'holdout'
                         and case['transport_mode'] == mode and case['data_scope'] == data_scope), None)
        selected.append(dict(run_id=profile['run_id'], plan_id=profile['plan_id'], signature=signature,
                             transport_mode=mode, data_scope=data_scope,
                             case_id=reusable['id'] if reusable else None))
        signatures.add(signature)
    return selected


def _groups(store, pattern, plans, evidence):
    groups, skipped = OrderedDict(), []
    for run_id in pattern['run_ids']:
        profile = _profile(store, run_id, plans, evidence)
        if profile is None:
            skipped.append(dict(run_id=run_id, reason='该任务没有可用方案'))
            continue
        groups.setdefault((profile['transport_mode'], profile['data_scope']), []).append(profile)
    return groups, skipped


def _state(pattern, mode, data_scope, development, holdouts, skipped):
    development_signatures = {case['signature'] for case in development}
    holdout_signatures = {case['signature'] for case in holdouts}
    ready = len(development_signatures) >= 1 and len(holdout_signatures) >= 2
    if not development_signatures:
        reason = '没有可冻结的开发案例'
    elif len(holdout_signatures) < 2:
        reason = f'至少需要两个不同出行条件的留出案例，当前只有 {len(holdout_signatures)} 个'
    else:
        reason = '已满足启动条件：至少一个开发案例和两个不同出行条件的留出案例'
    return dict(status='ready' if ready else 'blocked', reason=reason, trigger=pattern,
                transport_mode=mode, data_scope=data_scope,
                development_candidates=development, holdout_candidates=holdouts,
                development_case_ids=[case['case_id'] for case in development if case.get('case_id')],
                holdout_case_ids=[case['case_id'] for case in holdouts if case.get('case_id')],
                development_count=len(development_signatures), holdout_count=len(holdout_signatures),
                missing_development=max(0, 1 - len(development_signatures)),
                missing_holdouts=max(0, 2 - len(holdout_signatures)), skipped=skipped)


def readiness(store, *, threshold=2, max_development=3, failure_code=None):
    """Report whether a failure pattern can start a complete evolution chain, without model calls."""
    running = [job for job in store.list('evolution_jobs') if job['status'] in ('queued', 'running')]
    if running:
        return dict(status='busy', reason='已有进化任务在运行，请等待它结束', jobs=[job['id'] for job in running])
    patterns = failure_patterns(store, threshold)
    if failure_code:
        patterns = [pattern for pattern in patterns if pattern['code'] == failure_code]
    if not patterns:
        return dict(status='idle', reason='没有达到阈值的可改进失败模式',
                    patterns=failure_patterns(store, threshold))
    index = _case_index(store)
    plans, evidence = _indexes(store)
    best = None
    for pattern in patterns:
        groups, skipped = _groups(store, pattern, plans, evidence)
        if not groups:
            state = dict(status='blocked', reason='失败任务均没有可用方案', trigger=pattern,
                         development_count=0, holdout_count=0, missing_development=1,
                         missing_holdouts=2, skipped=skipped)
        for (mode, data_scope), profiles in groups.items():
            development = _development(store, profiles, max_development, index, skipped)
            if not development:
                state = _state(pattern, mode, data_scope, development, [], skipped)
            else:
                parent = active_policy(store, mode, data_scope)
                blocked = set(parent['development_signatures']) | {case['signature'] for case in development}
                holdouts = _holdouts(store, mode, data_scope, blocked, index, plans, evidence)
                state = _state(pattern, mode, data_scope, development, holdouts, skipped)
            if state['status'] == 'ready':
                return state
            if best is None or (state['holdout_count'], state['development_count']) > (
                    best['holdout_count'], best['development_count']):
                best = state
    return best or dict(status='idle', reason='没有达到阈值的可改进失败模式', patterns=patterns)


def _materialize(store, items, split, skipped):
    selected = {}
    for item in items:
        case = None
        if item.get('case_id'):
            try:
                case = store.get('evolution_cases', item['case_id'])
            except KeyError:
                case = None
        if case is None:
            try:
                case = freeze_case(store, item['run_id'], split)
            except ValueError as error:
                skipped.append(dict(run_id=item['run_id'], reason=str(error)))
                continue
        if case['split'] != split or case['signature'] != item['signature']:
            skipped.append(dict(run_id=item['run_id'], reason='案例分组或出行条件在扫描后发生变化'))
            continue
        selected[case['id']] = case
    return list(selected.values())


def start(store, lab, *, threshold=2, max_development=3, repeats=2, auto_promote=True, failure_code=None):
    """Scan failures; only submit when both development and held-out evidence exist."""
    state = readiness(store, threshold=threshold, max_development=max_development, failure_code=failure_code)
    if state['status'] != 'ready':
        return state
    skipped = list(state.get('skipped', []))
    development = _materialize(store, state['development_candidates'], 'development', skipped)
    holdouts = _materialize(store, state['holdout_candidates'], 'holdout', skipped)
    development_signatures = {case['signature'] for case in development}
    holdout_signatures = {case['signature'] for case in holdouts}
    mode, data_scope = state['transport_mode'], state['data_scope']
    parent = active_policy(store, mode, data_scope)
    blocked = set(parent['development_signatures']) | development_signatures
    if len(development_signatures) < 1 or len(holdout_signatures) < 2 or development_signatures & holdout_signatures:
        return dict(status='blocked', reason='案例在冻结时发生变化，未能凑齐启动条件', trigger=state['trigger'],
                    development_case_ids=[case['id'] for case in development],
                    holdout_case_ids=[case['id'] for case in holdouts], skipped=skipped)
    if any(case['signature'] in blocked for case in holdouts):
        return dict(status='blocked', reason='留出案例与开发案例或当前策略条件重叠', trigger=state['trigger'],
                    development_case_ids=[case['id'] for case in development],
                    holdout_case_ids=[case['id'] for case in holdouts], skipped=skipped)
    record = dict(id=uid(), trigger=state['trigger'], transport_mode=mode, data_scope=data_scope,
                  parent_id=parent['id'],
                  development_case_ids=[case['id'] for case in development],
                  holdout_case_ids=[case['id'] for case in holdouts], repeats=repeats,
                  auto_promote=auto_promote, status='submitted', skipped=skipped, created_at=now())
    store.put('evolution_auto_runs', record)
    job = lab.submit('propose', dict(
        parent_id=parent['id'], case_ids=record['development_case_ids'],
        auto_chain=dict(case_ids=record['development_case_ids'] + record['holdout_case_ids'],
                        repeats=repeats, auto_promote=auto_promote,
                        expected_active_id=parent['id'], auto_id=record['id'])))
    record.update(job_id=job['id'])
    store.put('evolution_auto_runs', record)
    return record
