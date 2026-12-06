"""Give the planner concrete repair targets before asking users to change conditions."""
from datetime import timedelta
from .conflicts import as_dict, explain_issue, dt
from pydantic import BaseModel, ConfigDict, field_validator
from .contracts import Activity


class ItemChange(BaseModel):
    model_config = ConfigDict(extra='allow')
    id: str


class PlanPatch(BaseModel):
    model_config = ConfigDict(extra='forbid')
    activity_updates: list[ItemChange] = []
    activity_removals: list[str] = []
    activity_additions: list[Activity] = []
    cost_updates: list[ItemChange] = []
    sections: dict = {}

    @field_validator('*', mode='before')
    @classmethod
    def empty_changes(cls, value, info):
        return ({} if info.field_name == 'sections' else []) if value is None else value


def repair_context(report, plan, req, attempts, evidence=()):
    data, requirements = as_dict(plan), as_dict(req)
    targets = []
    ordered = sorted(data.get('activities', []), key=lambda a: a['start'])
    for issue in report.get('issues', []):
        if issue.get('status') != 'fail':
            continue
        target = {**issue, 'reason': explain_issue(issue, data, requirements, report)}
        if issue['code'] in ('TIME_OVERLAP', 'TRANSFER_BUFFER_SHORT', 'SCHEDULE_LONG_WALK'):
            detail = str(issue.get('detail', ''))
            index = next((i for i, a in enumerate(ordered) if detail == a['id'] or detail.startswith(a['id']+' ')), None)
            if index is not None and index > 0:
                before, after = ordered[index-1], ordered[index]
                end = dt(before['end'])
                if end and end.utcoffset() is not None:
                    from .contracts import Activity
                    from .timing import required_before
                    earliest = end + timedelta(minutes=required_before(Activity.model_validate(before),Activity.model_validate(after)))
                    target['timing'] = {
                        'activity_id': after['id'], 'predecessor_id': before['id'],
                        'earliest_start_if_predecessor_unchanged': earliest.isoformat(),
                        'fixed_rail_activity': bool(after.get('rail_segment_id')),
                        'instruction': '此下界只针对当前前项；必须联动检查后续活动。若影响真实列车或预约，应提前、缩短或删减前面的可调整活动，不能推迟列车。',
                    }
                    alternatives=[]
                    source=before.get('location')
                    if before.get('rail_segment_id'):
                        source=next((s['to_station'].removesuffix('站')+'站' for j in data.get('rail_journeys',[]) for s in j['segments'] if s['id']==before['rail_segment_id']),source)
                    for item in evidence:
                        alternative=as_dict(item).get('values',{}).get('route_alternatives',{})
                        if alternative.get('activity_id')==after['id'] and alternative.get('to')==after.get('location') and alternative.get('from')==source:
                            alternatives.append(alternative)
                    target['route_alternatives']=alternatives
                    target['next_actions']=['优先采用已查询且符合用户条件的更合适交通方式，并核算费用。','若仍不合适，改用已查询的就近地点或调整活动顺序。','删除可选绕行，放大接驳时间块并压缩普通游览，保留真实车次和明确预约。']
        targets.append(target)
    from .loop import strategy
    family,next_strategy=strategy(report,attempts)
    from .repair_control import diagnosis
    scope=diagnosis(report,plan,attempts)
    primary_targets=[target for target in targets if target['code'] in scope['target_codes']]
    next_strategy=scope['instruction']+'；'+next_strategy
    from .loop import cost_category
    from .acceptance import budget_allowance
    MAX_BUDGET_OVERRUN_CENTS = budget_allowance(req)
    over=max(0,report.get('total_cents',0)-req.budget_cents)
    budget_target=None
    if over>MAX_BUDGET_OVERRUN_CENTS:
        costs={}
        for cost in plan.costs:
            category=cost_category(cost)
            costs[category]=costs.get(category,0)+(cost.unit_cents or 0)*cost.quantity
        budget_target={'budget_cents':req.budget_cents,'overrun_cents':over,
            'max_overrun_cents':MAX_BUDGET_OVERRUN_CENTS,'maximum_total_cents':req.budget_cents+MAX_BUDGET_OVERRUN_CENTS,
            'minimum_reduction_cents':over-MAX_BUDGET_OVERRUN_CENTS,'cost_categories':costs,
            'instruction':f'优先原预算内完成，预算差额最多允许 {MAX_BUDGET_OVERRUN_CENTS/100:g} 元。比较新增查询中的经济住宿、交通和餐饮替代项，保留已确认条件与完整费用，不能虚构报价。'}
        next_strategy='预算差额超过允许范围，选择经济替代项目并重新安排整套行程'
    computation=data.get('computation',{})
    computation={key:computation[key] for key in ('status','issues','missing_routes',
                  'deferred_activity_ids','minimum_visit_minutes') if key in computation}
    computation['conflicts']=list(dict.fromkeys(conflict for attempt in data.get('computation',{}).get('attempts',[])
                                                for conflict in attempt.get('conflicts',[])))
    return {**report, 'computation':computation, 'repair_targets': targets,
        'primary_repair_targets':primary_targets,
        'repair_scope':scope, 'attempts': attempts,'strategy_family':family,'next_strategy':next_strategy,
        'budget_target':budget_target,
        'strategy':next_strategy,
        'policy': '优先在原预算、日期、人数、房间和硬约束内自行解决。可以重排、删减或替换可调整活动；不确定的开放预约与价格仍保留未知。不能重复无效修改，也不能要求用户为方案计算或排程错误放宽条件。'}


def apply_activity_patch(previous, patch, verified_legs=None, protected_ids=()):
    """Allow real itinerary restructuring while keeping verified train legs intact."""
    original = previous['activities']
    existing = {a['id']: a for a in original}
    removals = set(patch.get('activity_removals', []))
    updates = patch.get('activity_updates', [])
    additions = patch.get('activity_additions', [])
    update_ids = [a['id'] for a in updates]
    addition_ids = [a['id'] for a in additions]
    if not removals <= existing.keys() or not set(update_ids) <= existing.keys():
        raise ValueError('活动修改或删除引用了不存在的活动')
    if len(update_ids) != len(set(update_ids)) or set(update_ids) & removals:
        raise ValueError('同一活动不能重复修改或同时删除与修改')
    if len(addition_ids) != len(set(addition_ids)) or set(addition_ids) & existing.keys():
        raise ValueError('新增活动必须使用唯一的新编号')
    verified_legs = verified_legs or {}
    for id in removals:
        if id in protected_ids:
            raise ValueError('不能删除已核实的城际自驾活动，必须围绕真实驾驶路线调整其他活动')
        segment = existing[id].get('rail_segment_id')
        if segment:
            leg = verified_legs.get(segment)
            duplicate_kept = leg and any(a['id'] not in removals and a.get('rail_segment_id') == segment
                and dt(a['start']) == leg.departure and dt(a['end']) == leg.arrival for a in original if a['id'] != id)
            if not duplicate_kept:
                raise ValueError('不能删除真实列车活动，必须围绕乘车时刻调整其他活动')
    for update in updates:
        old = existing[update['id']]
        if update['id'] in protected_ids and any(key in update and update[key] != old.get(key)
                for key in ('start','end','driving_journey_id','origin_location','destination_location')):
            raise ValueError('不能修改已核实城际自驾的路线或时间，只能调整其他活动')
        if old.get('rail_segment_id') and any(key in update and update[key] != old.get(key) for key in ('start', 'end', 'rail_segment_id')):
            candidate = {**old, **update}
            leg = verified_legs.get(candidate.get('rail_segment_id'))
            corrected = leg and dt(candidate['start']) == leg.departure and dt(candidate['end']) == leg.arrival
            if old['rail_segment_id'] in verified_legs and candidate.get('rail_segment_id') != old['rail_segment_id']:
                corrected = False
            if not corrected:
                raise ValueError('不能修改真实列车时刻或车段引用，只能纠正为本次查询的真实时刻')
    changes = {a['id']: a for a in updates}
    return [{**a, **changes.get(a['id'], {})} for a in original if a['id'] not in removals] + additions
