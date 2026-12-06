"""Retrieve versioned repair methods and validate their source cases before activation."""
import hashlib
import json

from .knowledge import tokens
from .store import now, uid


RECIPES = {
    'schedule': {'title': '先倒排固定交通和预约边界', 'text': '先用本次列车或预约时刻、接驳与缓冲倒排最晚离开时间，再安排可调整活动。联动核对前后活动，保留真实交通、必去地点和固定事项。', 'keywords': '返程 车次 接驳 早班 时间 冲突'},
    'budget': {'title': '先核算完整费用再比较替代项目', 'text': '按人数、间夜与方向重新核算完整费用，再比较本次证据支持的交通、住宿和可选活动。保留未知金额，遵守预算硬上限。', 'keywords': '预算 费用 便宜 节省'},
    'calculation': {'title': '修复计费数量和来源一致性', 'text': '检查费用单价、数量、类别和证据引用，恢复遗漏必要费用。仅在有本次新报价或明确取消可选项目时降低费用。', 'keywords': '费用 数量 人数 房间 重复'},
    'weather': {'title': '根据天气证据替换受影响活动', 'text': '按本次天气与预警的适用日期实际替换受影响户外活动，联动更新地点、接驳、费用和正文，重新核验全程。', 'keywords': '天气 暴雨 下雨 户外'},
    'semantic': {'title': '把用户要求逐项落实到活动和正文', 'text': '依据本轮语义复核指出的具体要求和活动，核对偏好、地点与叙事一致性。同步修改结构化活动及相关正文，并重新接受独立复核。', 'keywords': '偏好 必去 轻松 意图'},
    'content': {'title': '按实际可用窗口安排游览和用餐', 'text': '先检查真实抵达至离开的窗口，再安排同区域景点和就近用餐，保留现场参观与休息时间，重新查询接驳并复核全程。', 'keywords': '轻松 游览 用餐 步行 景点'},
}


def scope(evidence):
    types = {e.get('source_type') if isinstance(e, dict) else e.source_type for e in evidence}
    if 'simulated' in types:
        return 'simulated'
    return 'real' if 'real' in types else 'unknown'


def case_signature(req):
    data = req.model_dump(mode='json', exclude={'version', 'confirmed', 'source_message_ids'})
    if not data.get('rental_car'):
        data.pop('rental_car', None)
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def harvest(store, run, record, history, evidence):
    """Only retain known methods backed by a resolved issue and semantic review."""
    from .loop import issue_delta, strategy
    if len(history) < 2 or record['validation']['status'] == 'fail':
        return []
    if record['validation'].get('semantic_review', {}).get('status') != 'pass':
        return []
    change = issue_delta(history[0]['after_issues'], history[-1]['after_issues'])
    if not change['resolved_issues'] or change['introduced_issues'] or change['downgraded_issues']:
        return []
    family, _ = strategy({'issues': change['resolved_issues']}, [])
    if family not in RECIPES:
        return []
    data_scope = scope(evidence)
    mode = record['plan']['requirements'].get('transport_mode', 'rail')
    key = f'{family}:{mode}:{data_scope}:v1'
    from .contracts import Requirements
    req = Requirements.model_validate(record['plan']['requirements'])
    with store.lock:
        lesson = next((e for e in store.list('experiences') if e['id'] == key), None)
        if lesson is None:
            lesson = dict(id=key, family=family, transport_mode=mode, data_scope=data_scope,
                          version=1, revision=1, status='candidate', created_at=now(), **RECIPES[family])
            store.put('experiences', lesson)
        source = dict(id=run['id']+':'+key, session_id=run['session_id'], run_id=run['id'],
                      experience_id=key, plan_id=record['id'], signature=case_signature(req),
                      initial_issues=history[0]['after_issues'], created_at=now(),
                      strategies=[r['action'] for r in history[1:]],
                      resolved_codes=sorted({i['code'] for i in change['resolved_issues']}),
                      repair_rounds=len(history)-1)
        store.put('experience_cases', source)
        sources = [s for s in store.list('experience_cases') if s['experience_id'] == key]
        if lesson['status'] == 'candidate' and len({s['signature'] for s in sources}) >= 2:
            lesson = validate_and_activate(store, key, lesson['revision'])['experience']
    return [lesson]


def retrieve(store, req, *, codes=(), data_scope='real', limit=3):
    from .loop import strategy
    family = strategy({'issues': [{'code': c, 'status': 'fail'} for c in codes]}, [])[0] if codes else None
    query = ' '.join([req.destination, *req.preferences, *req.hard_constraints, '返程 接驳' if req.transport_mode == 'rail' else '自驾 时间'])
    term = ' OR '.join('"'+t+'"' for t in dict.fromkeys(tokens(query).split()))
    with store.lock, store.db:
        # Index reusable methods rather than trip snapshots.
        store.db.execute('CREATE VIRTUAL TABLE IF NOT EXISTS experience_fts USING fts5(id UNINDEXED, body)')
        store.db.execute('DELETE FROM experience_fts')
        candidates = [e for e in store.list('experiences') if e['status'] in ('active', 'trial')
                      and e['transport_mode'] == req.transport_mode and e['data_scope'] == data_scope
                      and e['family'] in RECIPES]
        store.db.executemany('INSERT INTO experience_fts VALUES (?,?)',
                             [(e['id'], tokens(e['title']+' '+e['text']+' '+e['keywords'])) for e in candidates])
        ranked = [r[0] for r in store.db.execute('SELECT id FROM experience_fts WHERE body MATCH ? ORDER BY bm25(experience_fts)', (term,))] if term else []
    def error_match(lesson):
        if lesson.get('learned'):
            return bool(set(codes) & set(lesson['resolved_codes']))
        return lesson['family'] == family

    selected = [e for e in candidates if e['id'] in ranked or error_match(e)]
    selected.sort(key=lambda e: (not error_match(e), not e.get('learned'), ranked.index(e['id']) if e['id'] in ranked else len(ranked), e['id']))
    sources = store.list('experience_cases')
    hits = []
    for lesson in selected[:limit]:
        cases = [case for case in sources if case['experience_id'] == lesson['id']
                 and case.get('experience_version', 1) == lesson['version']]
        if not cases:
            continue
        hit = {k: lesson[k] for k in ('id', 'version', 'family', 'title', 'text', 'data_scope')}
        for key in ('applies_when', 'avoid_when', 'status'):
            if key in lesson:
                hit[key] = lesson[key]
        hit['resolved_codes'] = lesson.get('resolved_codes') or sorted({code for case in cases for code in case['resolved_codes']})
        hit.update(match_reason='本轮错误类型匹配' if error_match(lesson) else '出行条件与方法关键词匹配',
                   verified_case_count=len({case['signature'] for case in cases}),
                   successful_actions=list(dict.fromkeys(action for case in cases for action in case['strategies'])))
        hits.append(hit)
    return hits


def validate_and_activate(store, experience_id, expected_revision):
    from .contracts import Plan, Evidence, Requirements
    from .validator import validate
    from .loop import issue_delta, issue_snapshots
    with store.lock:
        lesson = store.get('experiences', experience_id)
        if lesson['revision'] != expected_revision:
            raise ValueError('经验状态已更新，请刷新后重试')
        sources = [s for s in store.list('experience_cases') if s['experience_id'] == experience_id
                   and s.get('experience_version', 1) == lesson['version']]
        checks = []
        signatures = set()
        for source in sources:
            record = store.get('plans', source['plan_id'])
            plan = Plan.model_validate(record['plan'])
            req = Requirements.model_validate(record['plan']['requirements'])
            evidence = [Evidence.model_validate(e) for e in store.list('evidence') if e.get('run_id') == source['run_id']]
            report = validate(plan, req, evidence)
            if source.get('origin') == 'route_preflight':
                from .preflight_experience import source_passes
                repaired = source_passes(store, source, record, report, evidence)
            else:
                delta = issue_delta(source['initial_issues'], issue_snapshots(report, record['plan']))
                repaired = bool(delta['resolved_issues']) and not delta['introduced_issues'] and not delta['downgraded_issues']
            passed = (report['status'] != 'fail' and repaired
                      and record['validation'].get('semantic_review', {}).get('status') == 'pass')
            if passed:
                signatures.add(source['signature'])
            checks.append({'run_id': source['run_id'], 'plan_id': source['plan_id'], 'passed': passed})
        passed = len(signatures) >= (1 if lesson.get('learned') else 2) and all(c['passed'] for c in checks)
        validation = dict(id=uid(), experience_id=experience_id, checked_at=now(),
                          scope='saved_source_constraint_regression', checks=checks,
                          distinct_cases=len(signatures), passed=passed)
        store.put('experience_validations', validation)
        lesson.update(status=('trial' if lesson.get('learned') else 'active') if passed else 'candidate', validation_id=validation['id'],
                      revision=expected_revision+1)
        store.put('experiences', lesson)
        return {'experience': lesson, 'validation': validation}


def set_status(store, experience_id, expected_revision, status):
    with store.lock:
        lesson = store.get('experiences', experience_id)
        if lesson['revision'] != expected_revision:
            raise ValueError('经验状态已更新，请刷新后重试')
        lesson.update(status=status, revision=expected_revision+1)
        return store.put('experiences', lesson)
