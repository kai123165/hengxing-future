from datetime import datetime
from .contracts import Plan, Requirements, Evidence


def cost_quantity(basis, req, journeys=()):
    from .journey_time import lodging_nights
    nights=lodging_nights(req,journeys)
    return {'person':req.people,'room_night':req.rooms*nights,'person_direction':req.people*2,
        'person_day':req.people*((req.returning-req.departure).days+1),'total':1}[basis]


def validate(plan: Plan, req: Requirements, evidence: list[Evidence]):
    issues=[]
    def issue(code, status, detail): issues.append(dict(code=code,status=status,detail=detail))
    if plan.requirements.model_dump(exclude={'confirmed'}) != req.model_dump(exclude={'confirmed'}) or plan.requirement_version != req.version:
        issue('CONSTRAINT_CHANGED','fail','方案改变了已确认需求或使用过期需求版本')
    ids=set()
    total=0
    for cost in plan.costs:
        if cost.id in ids: issue('DUPLICATE_COST','fail',cost.id)
        ids.add(cost.id)
        expected=cost_quantity(cost.basis,req,plan.rail_journeys)
        if cost.quantity!=expected: issue('COST_QUANTITY','fail',f'{cost.label} 数量应为 {expected}')
        if cost.unit_cents is None: issue('PRICE_UNKNOWN','unknown',f'{cost.label} 缺少价格，不计为零')
        else: total+=cost.unit_cents*cost.quantity
        if cost.reliability!='real': issue('RESOURCE_UNKNOWN','unknown',f'{cost.label} 为 {cost.reliability}，不代表可预订')
    pricing = None
    if plan.budget_preflight:
        from .budget import summarize
        pricing = summarize(plan.costs, req)
    if total>req.budget_cents:
        if pricing and pricing['estimated_cents'] and pricing['quoted_cents']<=req.budget_cents:
            issue('BUDGET_EXCEEDED','fail',f'报价加估算上限共 ¥{total/100:,.2f}，高于预算，实际金额仍需核对')
        else:issue('BUDGET_EXCEEDED','fail',f'已知费用 {total/100:.2f} 元超出预算')
    required={'person_direction','room_night','person_day','total'}
    if any(c.category=='rail' and c.basis=='total' for c in plan.costs):required.discard('person_direction')
    if any(c.category=='rail' and c.basis=='person' for c in plan.costs):required.discard('person_direction')
    if not required.issubset({c.basis for c in plan.costs}): issue('COST_MISSING','unknown','缺少必要费用口径')
    ev={e.id:e for e in evidence}
    for item in [*plan.activities,*plan.costs]:
        if not item.evidence_ids: issue('RESOURCE_UNKNOWN','unknown',f'{item.id} 没有外部证据')
        for ref in item.evidence_ids:
            e=ev.get(ref)
            if e is None: issue('EVIDENCE_MISSING','fail',ref)
            elif e.source_type!='real' or str(req.departure) not in e.applicable_dates or str(req.returning) not in e.applicable_dates:
                issue('RESOURCE_UNKNOWN','unknown',f'{ref} 不是覆盖行程日期的真实资源证据')
    activities=sorted(plan.activities,key=lambda a:a.start.isoformat())
    from .railway import evidence_rail
    verified_rail,_=evidence_rail(evidence)
    canonical={j.id:j for j in verified_rail}
    if set(canonical)!={j.id for j in plan.rail_journeys}:issue('RAIL_EVIDENCE_MISSING','fail','方案遗漏或添加了本次铁路查询以外的候选')
    for journey in plan.rail_journeys:
        if journey.id not in canonical or journey.model_dump()!=canonical[journey.id].model_dump():
            issue('RAIL_EVIDENCE_CHANGED','fail','铁路班次与本次查询快照不一致')
    required_legs={s.id:s for j in verified_rail if j.recommended for s in j.segments}
    known_legs={s.id:s for j in verified_rail for s in j.segments}
    scheduled={}
    for a in activities:
        if a.rail_segment_id:
            if a.rail_segment_id not in known_legs:issue('RAIL_SEGMENT_UNKNOWN','fail',a.id)
            if a.rail_segment_id in scheduled:issue('RAIL_SEGMENT_DUPLICATE','fail',a.id)
            scheduled[a.rail_segment_id]=a
    for id,leg in required_legs.items():
        activity=scheduled.get(id)
        if activity is None:issue('RAIL_ACTIVITY_MISSING','fail',f'{leg.train_code} {leg.departure.isoformat()} 的实际乘车时间未列入日程；添加 rail_segment_id={id} 的列车活动')
        elif activity.start!=leg.departure or activity.end!=leg.arrival:
            issue('RAIL_TIME_MISMATCH','fail',f'{leg.train_code} 必须使用 {leg.departure.isoformat()}—{leg.arrival.isoformat()}，不可修改真实车次时刻')
    for a in activities:
        if a.start.utcoffset() is None or a.end.utcoffset() is None:
            issue('TIMEZONE_MISSING','fail',a.id); continue
        if a.end<=a.start or a.start.date()<req.departure or a.end.date()>req.returning: issue('ACTIVITY_DATE','fail',a.id)
        if a.transfer_minutes is None: issue('TRANSFER_UNKNOWN','unknown',a.id)
    from .timing import check
    if plan.schedule_mode=='flexible':
        from .quality import enabled
        if enabled():check(activities,issue)
        else:
            from .autotime import anchor
            check([a.model_copy(update={'transfer_minutes':0,'buffer_minutes':0}) for a in activities if anchor(a)],issue)
        issue('FLEXIBLE_SCHEDULE','unknown','普通日程由小序整理为弹性时段；按固定车次及预约优先，现场可缩短或删减游览。')
    else:check(activities,issue)
    if not activities: issue('ACTIVITIES_MISSING','fail','没有每日安排')
    from datetime import timedelta
    covered={a.start.date()+timedelta(days=i) for a in activities
             for i in range(max(0,(a.end.date()-a.start.date()).days)+1)}
    if len(covered)!=(req.returning-req.departure).days+1: issue('DAY_MISSING','fail','未覆盖全部出行日期')
    from .weather_risk import validate_weather
    weather=validate_weather(plan,req,evidence)
    issues.extend(weather['issues'])
    from .quality import preferences
    issues.extend(preferences(plan))
    from .planning_solver import computation_issues
    issues.extend(computation_issues(plan))
    from .journey_time import round_trip,bounds
    if round_trip(plan.rail_journeys):
        for a in activities:
            if a.rail_segment_id:continue
            if not any(start<=a.start and a.end<=end for start,end in bounds(a,req,plan.rail_journeys)):
                issue('SCHEDULE_LOCATION_WINDOW','fail',f'「{a.title}」超出实际抵达至离开该城市的可用时段')
    if plan.time_skeleton.get('partial'):
        issue('SCHEDULE_PARTIAL','unknown','保留已求解的车次与活动；缺少接驳或资源依据的事项另列待落实，不提供虚构时间。')
    status='fail' if any(i['status']=='fail' for i in issues) else 'unknown' if issues else 'pass'
    report = dict(status=status,issues=issues,total_cents=total,remaining_cents=req.budget_cents-total,plan_version=plan.version,weather=weather)
    if pricing is not None:report['budget_sources'] = pricing
    return report



from .report import render
