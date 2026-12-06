"""Read-only replay of a completed evolution loop from stored evidence."""
from statistics import median

from .evolution import active_policy

SEMANTIC = {0: '通过', 1: '提醒', 2: '未完成', 3: '失败'}


def _label(case):
    requirements = case.get('requirements') or {}
    budget = requirements.get('budget_cents')
    money = f" {budget // 100}元" if isinstance(budget, int) else ''
    return f"{requirements.get('origin', '?')}→{requirements.get('destination', '?')}{money}"


def _median(values):
    values = [value for value in values if value is not None]
    return round(median(values), 3) if values else None


def _total(values):
    values = [value for value in values if value is not None]
    return sum(values) if values else None


def _run_count(values):
    return len([value for value in values if value is not None])


def _arm(rows, arm):
    metrics = [row.get('metrics') or {} for row in rows if row.get('arm') == arm]
    return dict(
        runs=len(metrics),
        failures=[metric.get('failures') for metric in metrics],
        unknowns=[metric.get('unknowns') for metric in metrics],
        semantic=[SEMANTIC.get(metric.get('semantic_severity'), '未知') for metric in metrics],
        elapsed_seconds=_median([metric.get('elapsed_seconds') for metric in metrics]),
        tokens=_total([metric.get('tokens') for metric in metrics]),
        token_runs=_run_count([metric.get('tokens') for metric in metrics]),
        model_calls=_total([metric.get('model_calls') for metric in metrics]),
        call_runs=_run_count([metric.get('model_calls') for metric in metrics]),
        execution_failed=any(bool(metric.get('execution_failed')) for metric in metrics),
    )


def _list_text(values):
    return '/'.join('未完成' if value is None else str(value) for value in values)


def _findings(baseline, candidate):
    findings = []
    if candidate['execution_failed']:
        findings.append('候选存在执行失败的轮次')
    if any((value or 0) > 0 for value in candidate['failures']):
        findings.append(f"候选仍有失败（{_list_text(candidate['failures'])}），门禁要求失败数为 0")
    if any(value not in ('通过', '提醒') for value in candidate['semantic']):
        findings.append(f"语义复核未完成（{_list_text(candidate['semantic'])}），不能证明质量不退步")
    if baseline['tokens'] is not None and candidate['tokens'] is not None and candidate['tokens'] > baseline['tokens']:
        findings.append(f"Token 总量增加（{baseline['tokens']} → {candidate['tokens']}）")
    if (baseline['elapsed_seconds'] is not None and candidate['elapsed_seconds'] is not None
            and candidate['elapsed_seconds'] > baseline['elapsed_seconds']):
        findings.append(f"耗时中位数增加（{baseline['elapsed_seconds']}s → {candidate['elapsed_seconds']}s）")
    if (baseline['model_calls'] is not None and candidate['model_calls'] is not None
            and candidate['model_calls'] > baseline['model_calls']):
        findings.append(f"模型调用量增加（{baseline['model_calls']} → {candidate['model_calls']}）")
    return findings


def _comparison(case, rows):
    rows = [row for row in rows if row.get('case_id') == case['id']]
    baseline = _arm(rows, 'baseline')
    candidate = _arm(rows, 'candidate')
    findings = _findings(baseline, candidate)
    improved = (candidate['runs'] > 0 and not candidate['execution_failed']
                and all((value or 0) == 0 for value in candidate['failures'])
                and (candidate['unknowns'] != baseline['unknowns']
                     or candidate['semantic'] != baseline['semantic']
                     or candidate['elapsed_seconds'] != baseline['elapsed_seconds']
                     or candidate['tokens'] != baseline['tokens']))
    return dict(
        case_id=case['id'],
        label=_label(case),
        split=case['split'],
        baseline=baseline,
        candidate=candidate,
        findings=findings or ['该案例未发现明确退步'],
        status='blocked' if findings else ('improved' if improved else 'passed'),
    )


def _human_reason(reason, cases):
    for case in cases:
        reason = reason.replace(case['id'], _label(case))
    return reason


def build_replay(store):
    """Reconstruct the latest completed loop without calling a model or writing records."""
    evaluations = [record for record in store.list('policy_evaluations')
                   if record.get('status') == 'completed' and record.get('verdict') and record.get('rows')]
    if not evaluations:
        return dict(status='unavailable', real=True, model_calls=0,
                    reason='没有已完成的评测记录可回放')

    evaluation = max(evaluations, key=lambda record: record.get('finished_at') or record.get('created_at') or '')
    try:
        policy = store.get('execution_policies', evaluation['candidate_id'])
        parent = store.get('execution_policies', policy['parent_id'])
    except KeyError:
        return dict(status='unavailable', real=True, model_calls=0,
                    reason='评测对应的策略记录已不存在')

    case_ids = list((evaluation.get('case_hashes') or {}).keys())
    cases = [store.get('evolution_cases', case_id) for case_id in case_ids]
    cases = [case for case in cases if case]
    if not cases:
        return dict(status='unavailable', real=True, model_calls=0,
                    reason='评测对应的案例记录已不存在')

    comparisons = [_comparison(case, evaluation['rows']) for case in cases]
    active = active_policy(store, policy['transport_mode'], policy['data_scope'])
    auto_runs = [record for record in store.list('evolution_auto_runs') if record.get('trigger')]
    auto_run = max(auto_runs, key=lambda record: record.get('created_at') or '') if auto_runs else None
    trigger = auto_run.get('trigger') if auto_run else None
    if not trigger:
        from .evolution_auto import failure_patterns
        patterns = failure_patterns(store, 2)
        trigger = patterns[0] if patterns else None
    trigger = trigger or {}

    verdict = evaluation['verdict']
    passed = bool(verdict.get('passed'))
    promoted = any(history.get('action') == 'promote' and history.get('evaluation_id') == evaluation['id']
                   for history in store.list('policy_deployment_history'))
    reasons = [] if passed else [_human_reason(reason, cases) for reason in verdict.get('reasons', [])]
    development = [case for case in cases if case.get('split') == 'development']
    holdout = [case for case in cases if case.get('split') == 'holdout']
    candidate_title = policy['spec']['title']
    active_title = active['spec']['title']

    stages = [
        dict(id='observe', title='观测失败', status='completed',
             summary=f"{trigger.get('code', '同类失败')} × {trigger.get('failed_runs', '?')} 次",
             detail=f"失败任务均有保存方案：{trigger.get('with_plan', '?')}/{trigger.get('failed_runs', '?')}。只对重复失败启动实验。"),
        dict(id='freeze', title='冻结案例', status='completed',
             summary=f"开发 {len(development)} 例 · 留出 {len(holdout)} 例",
             detail='开发案例用于提出候选；留出案例不参与生成，只用于检验迁移。'),
        dict(id='propose', title='提出候选', status='completed',
             summary=f"{candidate_title} · v{policy['version']}",
             detail=policy['spec']['hypothesis']),
        dict(id='evaluate', title='成对执行', status='completed',
             summary=f"{len(evaluation['rows'])} 次执行 · {evaluation.get('repeats', 1)} 次重复",
             detail='新旧策略读取同一份冻结证据，不查询实时 MCP；原始执行仍调用模型。'),
        dict(id='gate', title='门禁判断', status='passed' if passed else 'blocked',
             summary='达到启用条件' if passed else '未达到启用条件',
             detail='；'.join(reasons) if reasons else '质量、未知项、Token、调用量与耗时均未退步。'),
        dict(id='deploy', title='处置', status='changed' if promoted else 'kept',
             summary=f"启用 {candidate_title}" if promoted else f"保持 {active_title} · v{active['version']}",
             detail=("该次评测通过门禁并完成切换。" if promoted and active['id'] == policy['id']
                     else f"该次评测曾触发切换；当前生效 {active_title} · v{active['version']}。" if promoted
                     else "门禁未通过（或当前版本已变化），保持原策略；可随时回退。")),
    ]

    return dict(
        status='completed',
        real=True,
        replay=True,
        model_calls=0,
        note='离线回放已完成的真实评测；不调用模型，不新增结果。',
        source=dict(evaluation_id=evaluation['id'],
                    auto_run_id=auto_run['id'] if auto_run else None,
                    candidate_id=policy['id'], parent_id=parent['id'],
                    engine_hash=evaluation.get('engine_hash'),
                    finished_at=evaluation.get('finished_at')),
        trigger=trigger,
        candidate=dict(id=policy['id'], title=candidate_title, version=policy['version'],
                       parent_id=parent['id'], parent_title=parent['spec']['title'],
                       hypothesis=policy['spec']['hypothesis']),
        active=dict(id=active['id'], title=active_title, version=active['version']),
        cases=dict(development=[dict(id=case['id'], label=_label(case)) for case in development],
                   holdout=[dict(id=case['id'], label=_label(case)) for case in holdout]),
        comparisons=comparisons,
        gate=dict(passed=passed, holdout_cases=len(holdout), repeats=evaluation.get('repeats', 1),
                  runs=len(evaluation['rows']), reasons=reasons),
        deployment=dict(changed=promoted, active_policy_id=active['id']),
        stages=stages,
        boundary='只回放有限冻结案例的已完成评测，不代表所有未来任务都已验证。',
    )
