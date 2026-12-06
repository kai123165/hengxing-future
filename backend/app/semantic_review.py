from pydantic import BaseModel, Field


class SemanticIssue(BaseModel):
    code: str = Field(min_length=1, max_length=80)
    status: str = Field(pattern=r'^(warn|fail)$')
    detail: str = Field(min_length=1, max_length=500)
    suggestion: str = Field(min_length=1, max_length=500)
    subject_id: str = ''


class PreferenceCheck(BaseModel):
    criterion_id: str = Field(max_length=40)
    status: str = Field(pattern=r'^(pass|warn|unknown)$')
    detail: str = Field(min_length=1, max_length=300)
    activity_ids: list[str] = Field(default_factory=list, max_length=6)


class SemanticReview(BaseModel):
    status: str = Field(pattern=r'^(pass|warn|fail)$')
    summary: str = Field(min_length=1, max_length=300)
    issues: list[SemanticIssue] = Field(default_factory=list, max_length=6)
    checked: list[str] = Field(default_factory=list, max_length=12)
    preference_checks: list[PreferenceCheck] = Field(default_factory=list, max_length=12)
    evidence_level: str = 'model_review'


def review_data(plan, req, deterministic):
    from .acceptance import compile_criteria
    return {
        'requirements': req.model_dump(mode='json'),
        'preferences_to_check': [criterion for criterion in compile_criteria(req)
                                 if criterion['kind'] == 'semantic' and criterion['level'] == 'preference'][:12],
        'plan': {
            'summary': plan.summary,
            'base': plan.base,
            'activities': [{
                'id': item.id,
                'title': item.title,
                'start': item.start.isoformat(),
                'end': item.end.isoformat(),
                'location': item.location,
                'city': item.city,
                'reason': item.reason,
                'optional': item.optional,
                'weather_exposure': item.weather_exposure,
                'weather_precautions': item.weather_precautions,
                'transportation': item.transportation,
                'transfer_minutes': item.transfer_minutes,
                'buffer_minutes': item.buffer_minutes,
                'transfer_reliability': item.transfer_reliability,
            } for item in plan.activities],
            'costs': [{
                'id': item.id,
                'label': item.label,
                'category': item.category,
                'basis': item.basis,
                'quantity': item.quantity,
                'unit_cents': item.unit_cents,
                'reliability': item.reliability,
            } for item in plan.costs],
            'weather_strategy': plan.weather_strategy,
            'weather_options': [item.model_dump(mode='json') for item in plan.weather_options],
            'daily_guides': [item.model_dump(mode='json') for item in plan.daily_guides],
            'unknowns': plan.unknowns,
            'transport': plan.transport,
            'lodging_food': plan.lodging_food,
        },
        'deterministic_validation': {key:deterministic[key] for key in (
            'status','issues','total_cents','remaining_cents','budget_sources','itinerary_quality',
            'weather_risk','acceptance') if key in deterministic},
    }


async def review(model, plan, req, deterministic):
    instruction = (
        '你是知微，独立的语义复核 Agent。只检查方案是否真正表达并遵守用户意图，不调用任何外部工具。'
        '确定性验证器已经检查预算、时间、证据、资源和硬约束；你不要重复其机械计算，也不要绕过或否决其结论。'
        '重点检查：目的地景点是否被当作真实游览目标；偏好与硬约束是否落实到活动和正文；日程叙事、天气策略与活动是否一致；'
        '轻松游检查折返、紧密衔接及用餐休息安排，结合可用窗口说明取舍。拍照偏好检查具体地点和时间段。'
        '按preferences_to_check逐条返回preference_checks，引用实际活动ID说明如何体现。未满足或存在取舍标warn，依据不足标unknown。'
        '两天游应包含两日游览，不能无理由把第二天清晨返程包装成正常两天游；真实长途或用户指定时刻造成的不足应说明限制。'
        '是否把估算或未知写成已确认；活动之间是否存在明显的语义矛盾、重复或不合逻辑的衔接。'
        '只能依据输入事实判断。缺少证据时使用 warn，不要编造地点、价格、车次、营业状态或预约结果。'
        '区分已确认约束与默认优化偏好。默认景点数量、重复游览、少折返等取舍，在没有违反用户明确要求且时间可行时使用warn并解释；不得自行把这些偏好升级为硬约束。'
        'status=pass 表示未发现实质语义问题；warn 表示需要提醒但不阻塞；fail 表示存在明确违背用户意图或正文与活动实质矛盾。'
        'issues 最多 6 条，detail 写清具体活动或段落，suggestion 给可执行修改。返回严格符合以下 schema 的 JSON：'
        + str(SemanticReview.model_json_schema())
    )
    raw = await model.json(instruction, review_data(plan, req, deterministic), max_tokens=1800)
    return SemanticReview.model_validate(raw).model_dump(mode='json')


def merge(report, semantic):
    merged = {**report, 'semantic_review': semantic}
    if semantic.get('status') == 'unknown':
        merged['issues'] = [*report.get('issues', []), {
            'code': 'SEMANTIC_REVIEW_UNAVAILABLE', 'status': 'unknown',
            'detail': '本轮语义复核未完成，用户意图与正文一致性仍待核实。'}]
        if merged['status'] == 'pass':
            merged['status'] = 'unknown'
    if semantic.get('status') != 'fail':
        return merged
    issues = list(report.get('issues', []))
    for item in semantic.get('issues', []):
        if item.get('status') != 'fail':
            continue
        code = str(item.get('code') or 'SEMANTIC_REVIEW_FAILED')
        if not code.startswith('SEMANTIC_'):
            code = 'SEMANTIC_' + code
        issues.append({
            'code': code,
            'status': 'fail',
            'detail': item.get('detail') or semantic.get('summary') or '语义复核发现方案与用户意图不一致',
            'subject_id': item.get('subject_id') or '',
            'suggestion': item.get('suggestion') or '',
            'source': 'semantic_review',
        })
    if not any(item.get('source') == 'semantic_review' for item in issues):
        issues.append({
            'code': 'SEMANTIC_REVIEW_FAILED',
            'status': 'fail',
            'detail': semantic.get('summary') or '语义复核发现方案与用户意图不一致',
            'source': 'semantic_review',
        })
    merged['issues'] = issues
    merged['status'] = 'fail'
    return merged
