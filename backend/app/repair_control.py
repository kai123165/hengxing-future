"""Choose repairs from failed constraints and assess changes against a checked checkpoint."""
import hashlib
import json

from .loop import issue_snapshots, issue_delta, repair_rank


def constraint_sources(plan):
    from .journey_time import user_booking
    sources=[]
    for activity in plan.activities:
        if activity.rail_segment_id or activity.driving_journey_id:
            source='tool'
        elif user_booking(activity,plan.requirements):
            source='user'
        else:
            source='model'
        sources.append({'activity_id':activity.id,'source':source,
                        'fixed':source in ('tool','user'),
                        'evidence_ids':activity.evidence_ids})
    return sources


def diagnosis(report,plan,attempts):
    """Resolve prerequisites before repairing their downstream symptoms."""
    snapshots=issue_snapshots(report,plan.model_dump(mode='json'))
    failures=[issue for issue in snapshots if issue['status']=='fail']
    groups={}
    for issue in failures:
        code=issue['code']
        if code.startswith(('RAIL_','DRIVING_ROUTE','DRIVING_EVIDENCE','DRIVING_SEGMENT')):
            operation='transport'
        elif code in ('SCHEDULE_DATA_MISSING','EVIDENCE_MISSING'):
            operation='evidence'
        elif code.startswith('WEATHER_'):
            operation='weather'
        elif code in ('TIME_OVERLAP','TRANSFER_BUFFER_SHORT','ACTIVITY_DATE','TIMEZONE_MISSING') or code.startswith('SCHEDULE_'):
            operation='schedule'
        elif code.startswith(('COST_','REPAIR_COST','REPAIR_PRICE')) or code=='DUPLICATE_COST':
            operation='calculation'
        elif code=='BUDGET_EXCEEDED':
            operation='budget'
        else:
            operation='semantic'
        groups.setdefault(operation,[]).append(issue)
    priority=('transport','evidence','weather','schedule','calculation','budget','semantic')
    operation=next((name for name in priority if name in groups),'semantic')
    targets=groups.get(operation,[])
    subjects={subject for issue in targets for subject in issue['subject'].split('|')}
    from .planning_candidates import planning_view
    pool=planning_view(plan).activities
    affected=[a for a in pool if a.id in subjects or a.start.date().isoformat() in subjects]
    dates={a.start.date().isoformat() for a in affected}
    # Unknown/global subjects require whole-plan context instead of an arbitrary local restriction.
    known_subjects={a.id for a in pool} | {a.start.date().isoformat() for a in pool}
    local=bool(affected) and subjects<=known_subjects and operation not in ('transport','budget','semantic','calculation')
    allowed=[a.id for a in pool if not local or a.start.date().isoformat() in dates]
    identities=sorted((a.city,a.location,a.rail_segment_id or '',a.driving_journey_id or '') for a in affected)
    key=hashlib.sha256(json.dumps({'operation':operation,'subjects':identities,
                                 'codes':sorted(i['code'] for i in targets)},sort_keys=True).encode()).hexdigest()
    actions={
        'transport':'重新核对并选择通过铁路或自驾验证的交通候选，再围绕交通窗口安排活动',
        'evidence':'先解决缺失路线端点，优先采用已查具体地点和路线，缺资料时补查对应工具',
        'weather':'替换风险时段的活动，同步费用和正文',
        'schedule':'由排程器计算时段，模型只调整活动候选、顺序、交通方式与必要停留',
        'calculation':'先恢复完整费用并重算数量，再选择有来源的替代项目',
        'budget':'比较完整成本并替换有来源的经济候选',
        'semantic':'按具体复核意见修改活动或正文，并遵守已通过的确定性约束',
    }
    tried=[attempt for attempt in attempts if attempt.get('root_key')==key]
    return {'operation':operation,'root_key':key,'target_codes':sorted({i['code'] for i in targets}),
            'allowed_activity_ids':allowed,'affected_dates':sorted(dates),'local':local,
            'attempted_actions':[a['strategy'] for a in tried],
            'instruction':actions[operation], 'constraint_sources':constraint_sources(plan)}


def assess(checkpoint,previous,candidate,report):
    before=issue_snapshots(previous,checkpoint.model_dump(mode='json'))
    after=issue_snapshots(report,candidate.model_dump(mode='json'))
    delta=issue_delta(before,after)
    protected_prefixes=('RAIL_','DRIVING_','INTENT_','WEATHER_','REPAIR_')
    regressions=[i for i in delta['introduced_issues'] if i['code'].startswith(protected_prefixes)
                 or i['code'] in ('CONSTRAINT_CHANGED','PREFERENCE_VIOLATION')]
    regressed=bool(regressions or delta['downgraded_issues'])
    improved=not regressed and repair_rank(report)<repair_rank(previous)
    return {'accepted':not regressed and repair_rank(report)<=repair_rank(previous),
            'improved':improved,'introduced_hard_issues':regressions,
            'resolved_count':len(delta['resolved_issues']),
            'introduced_count':len(delta['introduced_issues']),
            'downgraded_count':len(delta['downgraded_issues'])}


def validate_scope(previous,patch,scope):
    """A local edit may change its affected day, while additions obey the same boundary."""
    if not scope or not scope['local']:
        return
    allowed=set(scope['allowed_activity_ids'])
    changed={a['id'] for a in patch.get('activity_updates',[])} | set(patch.get('activity_removals',[]))
    if changed-allowed:
        raise ValueError('局部修复修改了影响范围之外的活动，应保留其他日期或请求扩大重排范围')
    dates=set(scope['affected_dates'])
    updates=[{**a,**change} for change in patch.get('activity_updates',[])
             for a in previous['activities'] if a['id']==change['id']]
    for activity in [*updates,*patch.get('activity_additions',[])]:
        if str(activity['start'])[:10] not in dates or str(activity['end'])[:10] not in dates:
            raise ValueError('局部修复活动超出已确定的受影响日期')


def route_alternative(plan,report,evidence):
    """Apply a queried faster mode as a candidate, then let the normal solver and checks decide."""
    affected={i['subject'] for i in issue_snapshots(report,plan.model_dump(mode='json'))
              if i['status'] in ('fail','warn') and i['code'] in ('TRANSFER_BUFFER_SHORT','SCHEDULE_LONG_WALK')}
    affected={subject for group in affected for subject in group.split('|')}
    if not affected:
        return None
    rules=' '.join([*plan.requirements.hard_constraints,*plan.requirements.preferences])
    result=plan.model_copy(deep=True)
    changed=False
    for activity in result.activities:
        if activity.id not in affected:
            continue
        options=[]
        for source in evidence:
            alternative=source.values.get('route_alternatives',{})
            if (alternative.get('activity_id')==activity.id and
                alternative.get('from')==activity.origin_location and alternative.get('to')==activity.location):
                options.extend(alternative['options'])
        options=[option for option in options if option['minutes']<(activity.transfer_minutes or 0)
                 and not (option['travel_mode']=='driving' and any(word in rules for word in ('不打车','不坐出租','不乘出租')))
                 and not (option['travel_mode']=='transit' and any(word in rules for word in ('不坐公交','不坐地铁','不乘公共交通')))]
        if not options:
            continue
        # A quoted fare for the old mode cannot establish a fare for the alternative.
        if any(cost.category=='local_transport' and cost.unit_cents is not None and cost.reliability=='real'
               for cost in result.costs):
            continue
        choice=min(options,key=lambda option:option['minutes'])
        activity.travel_mode=choice['travel_mode']
        activity.transfer_minutes=choice['minutes']
        activity.transfer_reliability='real'
        activity.evidence_ids=list(dict.fromkeys([*activity.evidence_ids,choice['evidence_id']]))
        activity.transportation=f'采用已查询的替代接驳，约 {choice["minutes"]} 分钟，费用仍按本次费用表的来源口径核对。'
        changed=True
    return result if changed else None


def rebalance_visits(plan,report):
    """Propose moving an existing flexible visit from a surplus day to an underfilled day."""
    from datetime import datetime,time
    from .itinerary_policy import visit_activity
    from .journey_time import protected
    days=report.get('itinerary_quality',{}).get('days',[])
    deficits=[day for day in days if day['visit_count']<day['minimum_visits']]
    surplus={day['date']:day['visit_count']-day['minimum_visits'] for day in days
             if day['visit_count']>day['minimum_visits']}
    if not deficits or not surplus:
        return None
    result=plan.model_copy(deep=True)
    moved=False
    for target in deficits:
        existing={a.location for a in result.activities if str(a.start.date())==target['date'] and visit_activity(a)}
        options=[a for a in result.activities if surplus.get(str(a.start.date()),0)>0 and visit_activity(a)
                 and a.location not in existing and not protected(a,result.requirements)
                 and not a.visit_windows]
        if not options:
            continue
        activity=options[-1]
        surplus[str(activity.start.date())]-=1
        duration=activity.end-activity.start
        activity.start=datetime.combine(datetime.fromisoformat(target['date']).date(),time(9),activity.start.tzinfo)
        activity.end=activity.start+duration
        activity.transfer_minutes=None
        activity.transfer_reliability='unknown'
        activity.transfer_predecessor_id=None
        activity.origin_location=''
        activity.destination_location=''
        moved=True
    return result if moved else None
