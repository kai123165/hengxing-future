"""Continuation, bounded repair strategies and independently checked repair records."""
import copy,hashlib,json,re
from collections import Counter
from datetime import datetime,timezone
from .contracts import Plan
from .store import uid

TTL={'traffic':300,'weather':600,'hotel':7200,'spots':7200,'food':7200,'knowledge':86400}
MAX_BUDGET_OVERRUN_CENTS=40000

def source_plan(store,run):
    context=run.get('retry_context') or {}
    if not context.get('source_plan_id'):return None
    try:
        record=store.get('plans',context['source_plan_id'])
        if record['session_id']!=run['session_id'] or record['run_id']!=context.get('source_run_id'):return None
        old=store.get('runs',record['run_id'])
        ignore={'budget_cents','budget_policy','version','source_message_ids','confirmed','preferences','hard_constraints','departure','returning','people','rooms'}
        old_req={'transport_mode':'rail','rental_car':False,**old['requirements']}
        new_req={'transport_mode':'rail','rental_car':False,**run['requirements']}
        if {k:v for k,v in old_req.items() if k not in ignore}!={k:v for k,v in new_req.items() if k not in ignore}:return None
        return record
    except KeyError:return None

def reuse_queries(store,run,tasks,emit):
    record=source_plan(store,run)
    if not record:return tasks,[]
    ignored={'budget_cents','budget_policy','version','source_message_ids','confirmed'}
    if {k:v for k,v in {'rental_car':False,**record['plan']['requirements']}.items() if k not in ignored}!={k:v for k,v in {'rental_car':False,**run['requirements']}.items() if k not in ignored}:
        return tasks,[]
    old=store.get('runs',record['run_id']);snap=run.get('platform_snapshot',{});prior=old.get('platform_snapshot',{})
    if old['tool_snapshot']!=run['tool_snapshot'] or any(snap.get(k)!=prior.get(k) for k in ('agents','workflows','settings')):return tasks,[]
    # Reusing an intermediate node could bypass its updated dependency inputs.
    if any(t.dependencies for t in tasks) or len({t.capability for t in tasks})!=len(tasks):return tasks,[]
    latest={}
    for item in reversed(store.list('task_attempts')):
        if item['id'].startswith(old['id']+':') and item['status'] in ('succeeded','reused'):latest[item['assignment']['capability']]=item
    remaining=[];reused=[]
    for task in tasks:
        budget_retry=any(i.get('code')=='BUDGET_EXCEEDED' and i.get('status')=='fail'
                         for i in (run.get('retry_context') or {}).get('issues',[]))
        if task.capability=='traffic' and (budget_retry or old['requirements']['budget_cents']!=run['requirements']['budget_cents']):
            remaining.append(task)
            continue
        item=latest.get(task.capability);value=None
        if item:
            try:
                value=store.get('evidence',item['result']['id'])
                stamp=datetime.fromisoformat(value['queried_at'])
                age=(datetime.now(timezone.utc)-stamp).total_seconds() if stamp.utcoffset() is not None else -1
                if not (value.get('run_id')==old['id'] and value['source_type']=='real' and value.get('values') and not value['values'].get('errors') and
                    set((run['requirements']['departure'],run['requirements']['returning']))<=set(value['applicable_dates']) and 0<=age<=TTL[task.capability]):value=None
            except (KeyError,ValueError,TypeError):value=None
        if value:
            value=copy.deepcopy(value);original=value['id'];value['id']=uid();value['run_id']=run['id']
            value['reused_from']={'run_id':old['id'],'evidence_id':original,'queried_at':value['queried_at']}
            if 'driving' in value['values']:
                for journey in value['values']['driving'].get('journeys',[]):
                    journey['id']=value['id']+'-'+journey['direction'];journey['evidence_id']=value['id']
            if 'railway' in value['values']:
                for journey in value['values']['railway'].get('journeys',[]):journey['evidence_id']=value['id']
            reused.append(value)
            store.put('task_attempts',{'id':run['id']+':'+task.task_id+':reuse','status':'reused','assignment':{'capability':task.capability,'task_id':task.task_id},'result':value})
            emit('evidence.reused',task.capability,'success','复用仍在有效期内的查询快照',task_id=task.task_id,source_run_id=old['id'],queried_at=value['queried_at'])
            emit('task.succeeded',task.capability,'success','有效查询快照已复核并复用',task_id=task.task_id,reused=True)
        else:remaining.append(task)
    return remaining,reused

def continue_plan(record,req,evidence):
    if not record:return None
    if any(record['plan']['requirements'].get(k)!=req.model_dump(mode='json')[k] for k in ('departure','returning','people','rooms')):
        return None
    if record.get('status') in ('budget_blocked','driving_confirmation') or not record['plan'].get('activities'):return None
    old_mode=record['plan'].get('requirements',{}).get('transport_mode','rail')
    if old_mode!=req.transport_mode:return None
    from .planning_candidates import planning_view
    data=planning_view(Plan.model_validate(record['plan'])).model_dump(mode='json')
    evidence=[item if isinstance(item,dict) else item.model_dump(mode='json') for item in evidence]
    if req.transport_mode=='driving':
        from .driving import evidence_driving,driving_costs
        journeys,notes=evidence_driving(evidence)
        old={j['id']:j for j in data.get('driving_journeys',[])}
        def key(j):return tuple(str(j.get(k)) for k in ('direction','origin','destination','origin_point','destination_point','distance_meters','duration_seconds','tolls_cents'))
        fresh={key(j.model_dump(mode='json')):j.id for j in journeys}
        old_selected={key(j) for j in data.get('driving_journeys',[]) if j['recommended']}
        new_selected={key(j.model_dump(mode='json')) for j in journeys if j.recommended}
        if old_selected!=new_selected:return None
        for a in data['activities']:
            if a.get('driving_journey_id'):
                journey=old.get(a['driving_journey_id'])
                if not journey or key(journey) not in fresh:return None
                a['driving_journey_id']=fresh[key(journey)]
        data.update(requirements=req.model_dump(mode='json'),requirement_version=req.version,
            rail_journeys=[],rail_query_notes=[],driving_journeys=[j.model_dump(mode='json') for j in journeys],driving_query_notes=notes)
        available={e['id'] for e in evidence};aliases={e['reused_from']['evidence_id']:e['id'] for e in evidence if e.get('reused_from')}
        for item in [*data['activities'],*data['costs']]:
            old_refs=item.get('evidence_ids',[])
            item['evidence_ids']=list(dict.fromkeys(aliases.get(ref,ref) for ref in old_refs if aliases.get(ref,ref) in available))
        data['costs']=[c for c in data['costs'] if c['id'] not in ('driving_tolls','driving_fuel_parking')]
        data['costs'].extend(c.model_dump(mode='json') for c in driving_costs(req,evidence))
        return data
    from .railway import evidence_rail,recommended_rail_cost
    journeys,notes=evidence_rail(evidence)
    old={s['id']:s for j in data.get('rail_journeys',[]) for s in j['segments']}
    def key(s):return tuple(str(s.get(k)) for k in ('train_code','from_station','to_station','departure','arrival'))
    fresh={key(s.model_dump(mode='json')):s.id for j in journeys for s in j.segments}
    old_selected={key(s) for j in data.get('rail_journeys',[]) if j['recommended'] for s in j['segments']}
    new_selected={key(s.model_dump(mode='json')) for j in journeys if j.recommended for s in j.segments}
    if old_selected!=new_selected:return None
    for a in data['activities']:
        if a.get('rail_segment_id'):
            segment=old.get(a['rail_segment_id'])
            if not segment or key(segment) not in fresh:return None
            a['rail_segment_id']=fresh[key(segment)]
    data.update(requirements=req.model_dump(mode='json'),requirement_version=req.version,
        rail_journeys=[j.model_dump(mode='json') for j in journeys],rail_query_notes=notes)
    # Keep prior evidence references valid only when they remain in this run.
    available={e['id'] for e in evidence};aliases={e['reused_from']['evidence_id']:e['id'] for e in evidence if e.get('reused_from')}
    for item in [*data['activities'],*data['costs']]:
        old_refs=item.get('evidence_ids',[])
        item['evidence_ids']=list(dict.fromkeys(aliases.get(ref,ref) for ref in old_refs if aliases.get(ref,ref) in available))
        if old_refs and not item['evidence_ids'] and item.get('reliability')=='real':item['reliability']='estimate'
    rail_cost=recommended_rail_cost(journeys,req.people)
    prior_rail=next((c for c in data['costs'] if c['id']=='verified_rail_transport'),None)
    if rail_cost and prior_rail:
        prior_rail.update(rail_cost.model_dump(mode='json'))
    elif prior_rail or rail_cost:
        return None
    return data

def cost_category(c):
    if c.category!='other':return c.category
    for name,pattern in [('rail','铁路|高铁|火车|车票'),('lodging','住宿|客房|酒店'),('food','餐饮|餐费|用餐'),('local_transport','市内交通|接驳|打车|出租'),('tickets','门票'),('reserve','预留|备用')]:
        if re.search(pattern,c.label):return name
    return 'other'

def guard_repair(plan,baseline,report):
    if not baseline:return report
    from .journey_time import mainline_activities
    old=mainline_activities(Plan.model_validate(baseline),plan.requirements);issues=[]
    if plan.time_skeleton:
        from .journey_time import normalize
        old=normalize(old,plan.requirements)
    current_activity_ids={a.id for a in plan.activities}
    optional_removed={a.id for a in old.activities if a.optional and a.id not in current_activity_ids}
    def linked_removal(cost):
        return cost.category=='tickets' and bool(cost.activity_ids) and set(cost.activity_ids)<=optional_removed
    def fail(code,detail,**target):issues.append(dict(code=code,status='fail',detail=detail,**target))
    for category in {cost_category(c) for c in old.costs}-{'other'}:
        before=[c for c in old.costs if cost_category(c)==category];after=[c for c in plan.costs if cost_category(c)==category]
        if not after:
            if not all(linked_removal(c) for c in before):fail('REPAIR_COST_REMOVED',f'修复遗漏了必要费用「{before[0].label}」，不能据此认定预算已经满足',cost_category=category)
        elif any(c.unit_cents is not None for c in before) and all(c.unit_cents is None for c in after):
            fail('REPAIR_PRICE_UNKNOWN',f'「{before[0].label}」从有金额改成待核实，不能算作预算节省',cost_category=category)
        elif after:
            old_total=sum(c.unit_cents*c.quantity for c in before if c.unit_cents is not None)
            new_total=sum(c.unit_cents*c.quantity for c in after if c.unit_cents is not None)
            if new_total<old_total:
                if sum(c.unit_cents is None for c in after)>sum(c.unit_cents is None for c in before):
                    fail('REPAIR_PRICE_UNKNOWN',f'「{before[0].label}」所在费用类别的部分金额变成未知，不能计作节省',cost_category=category)
                missing=[c for c in before if c.id not in {x.id for x in after}]
                sources={ref for c in before for ref in c.evidence_ids}
                replacement=any(set(c.evidence_ids)-sources for c in after)
                removed_activities=[a for a in old.activities if a.id in optional_removed]
                removable=category=='tickets' and missing and all(linked_removal(c) or any(a.location and a.location in c.label or c.label in a.title for a in removed_activities) for c in missing)
                if missing and not replacement and not removable:
                    fail('REPAIR_COST_REMOVED',f'修复少列了「{missing[0].label}」等费用，需要保留完整费用或提供替代项目的支持来源',cost_category=category)
    current={c.id:c for c in plan.costs}
    for c in old.costs:
        other=current.get(c.id)
        if other and c.unit_cents is not None and other.unit_cents is not None and other.unit_cents<c.unit_cents and (not other.evidence_ids or (c.label,c.basis,c.evidence_ids)==(other.label,other.basis,other.evidence_ids)):
            fail('REPAIR_PRICE_UNSUPPORTED',f'「{c.label}」在项目、计价口径及来源未变的情况下调低单价，需要查询支持的替代项目或新报价',cost_id=c.id)
    from .autotime import anchor
    from .timing import movable_logistics
    from .quality import required_activity
    activities={a.id:a for a in plan.activities}
    for a in old.activities:
        other=activities.get(a.id)
        if plan.time_skeleton.get('partial') and not other and a.id in {
            row['id'] for row in plan.time_skeleton.get('pending_actions',[])}:
            from .journey_time import protected
            if not protected(a,plan.requirements):continue
        if anchor(a) and not a.rail_segment_id and not movable_logistics(a):
            if not other or (a.start,a.end)!=(other.start,other.end):fail('REPAIR_FIXED_CHANGED',f'「{a.title}」是固定事项，不能删除或移动其已确认时间')
        elif required_activity(a,old.requirements) and not a.rail_segment_id and not other and not movable_logistics(a):
            if not any(x.location and x.location==a.location and x.title==a.title for x in plan.activities):fail('REPAIR_REQUIRED_REMOVED',f'修复删除了必须保留的「{a.title}」')
    if not issues:return report
    result={**report,'issues':[*report['issues'],*issues],'status':'fail'}
    return result

def recover_costs(plan, baseline, report, req):
    """Undo rejected cost edits and recalculate quantities from confirmed inputs."""
    from .validator import cost_quantity
    previous=Plan.model_validate(baseline).costs if baseline else []
    categories={i['cost_category'] for i in report['issues'] if 'cost_category' in i}
    rejected={i['cost_id'] for i in report['issues'] if i['code']=='REPAIR_PRICE_UNSUPPORTED'}
    originals={c.id:c for c in previous if c.id in rejected or cost_category(c) in categories}
    costs=[originals.pop(c.id,c) for c in plan.costs if cost_category(c) not in categories or c.id in originals]
    costs.extend(originals.values())
    costs=[c.model_copy(update={'quantity':cost_quantity(c.basis,req,plan.rail_journeys)}) for c in costs]
    if costs==plan.costs:return plan,[]
    changes=[{'field':'costs','action':'restore_and_recalculate',
        'before':[c.model_dump(mode='json') for c in plan.costs],'after':[c.model_dump(mode='json') for c in costs]}]
    revised=plan.model_copy(update={'costs':costs,
        'budget_advice':['以本轮重新核算的费用表为准。预订前核对酒店、交通和活动价格，并保留未确认费用。']})
    return revised,changes


def repair_rank(report):
    failures=[i['code'] for i in report['issues'] if i['status']=='fail']
    critical=sum(code.startswith(('RAIL_','DRIVING_','INTENT_','WEATHER_','REPAIR_FIXED','REPAIR_REQUIRED'))
                 or code in ('CONSTRAINT_CHANGED','PREFERENCE_VIOLATION') for code in failures)
    unknowns=sum(i['status']=='unknown' for i in report['issues'])
    deterministic=sum(code!='BUDGET_EXCEEDED' and not code.startswith('SEMANTIC_') for code in failures)
    return (critical,deterministic,len(failures),
            unknowns,max(0,-report['remaining_cents']))


def fingerprint(plan):
    data=plan.model_dump(mode='json')
    activities=[{k:a.get(k) for k in ('start','end','location','city','travel_mode','transfer_minutes',
                                    'buffer_minutes','rail_segment_id','driving_journey_id','fixed_time','optional',
                                    'weather_exposure','weather_precautions','includes_transfer')}
                for a in data['activities']]
    costs=[{k:c.get(k) for k in ('label','unit_cents','quantity','basis','category','reliability','evidence_ids')}
           for c in data['costs']]
    semantic={'activities':sorted(activities,key=lambda a:json.dumps(a,sort_keys=True)),
              'costs':sorted(costs,key=lambda c:json.dumps(c,sort_keys=True))}
    return hashlib.sha256(json.dumps(semantic,sort_keys=True,ensure_ascii=False).encode()).hexdigest()

def strategy(report,attempts):
    codes={i['code'] for i in report.get('issues',[]) if i['status']=='fail'}
    if any(c.startswith('WEATHER_') for c in codes):family='weather';choices=['替换受天气影响的户外活动','改为室内或住宿休息并重核费用','重排当天动线和天气备选']
    elif any(c.startswith(('REPAIR_','COST_')) or c=='DUPLICATE_COST' for c in codes):family='calculation';choices=['恢复遗漏费用并核对数量与来源','保留完整费用，采用查询支持的替代项目','重新核算全部费用与必要支出']
    elif 'BUDGET_EXCEEDED' in codes:family='budget';choices=['核对费用数量及重复计费','比较查询支持的住宿和交通替代项','精简可选收费活动并重排动线']
    elif any(c.startswith('SEMANTIC_') for c in codes):family='semantic';choices=['根据复核意见修正活动与正文中的具体不一致','重新核对涉及的用户偏好、地点和行程叙事','保留已确认事实并重新整理受影响的安排']
    elif codes & {'SCHEDULE_CONTENT_SPARSE','SCHEDULE_VISIT_TOO_SHORT','SCHEDULE_MEAL_MISSING','SCHEDULE_LONG_WALK'}:family='content';choices=['按每日可用窗口补齐主要景点与用餐，并改用更合适的接驳','选择同区域景点和就近用餐，保留合理现场游览时间','按每天两个主要景点重新编排，不用酒店休息或交通凑数']
    else:family='schedule';choices=['重排接驳与前后活动衔接','调整活动顺序与就近动线','缩短或删减可选绕行，保留固定事项']
    index=min(sum(a.get('strategy_family')==family for a in attempts),len(choices)-1)
    return family,choices[index]

def issue_snapshots(report,plan):
    """Match each rule to its subject; equal rule counts can hide new conflicts."""
    items=[*plan.get('activities',[]),*plan.get('costs',[])]
    snapshots=[]
    for issue in (report or {}).get('issues',[]):
        detail=issue.get('detail','');code=issue['code']
        subject=issue.get('activity_id') or issue.get('cost_id') or issue.get('subject_id')
        if not subject:
            # Prefer explicit IDs: repeated titles on different days are not one issue.
            matches=[item['id'] for item in items if re.search(r'(?<![\w-])'+re.escape(item['id'])+r'(?![\w-])',detail)]
            if not matches:
                matches=[item['id'] for item in items if any(name and name in detail for name in (item.get('title',''),item.get('label','')))]
            subject='|'.join(sorted(set(matches)))
        if not subject:subject='global' if code in ('BUDGET_EXCEEDED','COST_MISSING','CONSTRAINT_CHANGED','DAY_MISSING','ACTIVITIES_MISSING') else detail
        family='time' if code in ('TIME_OVERLAP','TRANSFER_BUFFER_SHORT','SCHEDULE_FLEX','TRANSFER_UNKNOWN') else code
        snapshots.append({**issue,'key':code+':'+subject,'subject':subject,'family':family})
    return snapshots


def issue_delta(before,after):
    old=Counter(i['key'] for i in before if i['status']=='fail');new=Counter(i['key'] for i in after if i['status']=='fail')
    unknown=Counter(i['key'] for i in after if i['status']=='unknown')
    removed=old-new;downgraded=removed & unknown
    for issue in before:
        key=issue['key']
        if issue['status']=='fail' and removed[key]>downgraded[key] and any(i['status']=='unknown' and i.get('subject')==issue.get('subject') and i.get('family')==issue.get('family') for i in after):downgraded[key]=removed[key]
    resolved=removed-downgraded;introduced=new-old;persisting=old & new
    # A lower known subtotal does not resolve budget when prices disappeared.
    budget_unverified=any(i['code'] in ('PRICE_UNKNOWN','COST_MISSING') or i['code'].startswith('REPAIR_') for i in after)
    if budget_unverified:
        for key in list(resolved):
            if key.startswith('BUDGET_EXCEEDED:'):downgraded[key]+=resolved.pop(key)
    def rows(counts,pool):
        remaining=counts.copy();result=[]
        for i in pool:
            if remaining[i['key']]>0:result.append(i);remaining[i['key']]-=1
        return result
    return {'resolved_issues':rows(resolved,before),'introduced_issues':rows(introduced,after),
        'persisting_issues':rows(persisting,after),'downgraded_issues':rows(downgraded,before)}


def repair_summary(history):
    if not history:return None
    first,last=history[0],history[-1]
    comparison=issue_delta(first['after_issues'],last['after_issues']) if len(history)>1 else {k:[] for k in ('resolved_issues','introduced_issues','persisting_issues','downgraded_issues')}
    repair_usage=[r.get('observations') or {} for r in history[1:]]
    return {'scope':'same_run_first_vs_latest','rounds':max(0,len(history)-1),'initial_failures':len([i for i in first['after_issues'] if i['status']=='fail']),
        'final_failures':last['remaining_count'],'resolved':len(comparison['resolved_issues']),'introduced':len(comparison['introduced_issues']),
        'downgraded':len(comparison['downgraded_issues']),'final_unknowns':last['unknown_count'],
        'elapsed_seconds':round(sum(r.get('elapsed_seconds',0) for r in repair_usage),3),
        'tool_calls':sum(r.get('tool_calls',0) for r in repair_usage),'model_calls':sum(r.get('model_calls',0) for r in repair_usage),
        'cost_amount':None,'first_plan_version':first['plan_version'],'latest_plan_version':last['plan_version']}


def loop_record(plan,report,prior,previous,action,observations=None):
    from .conflicts import explain_issue
    before=[i for i in (prior or {}).get('issues',[]) if i['status']=='fail'];after=[i for i in report['issues'] if i['status']=='fail']
    current=plan.model_dump(mode='json')
    before_issues=issue_snapshots(prior,previous or current);after_issues=issue_snapshots(report,current)
    delta=issue_delta(before_issues,after_issues)
    resolved=len(delta['resolved_issues']);introduced=len(delta['introduced_issues'])
    changes=[]
    if previous:
        prior_items={a['id']:a for a in previous['activities']}
        for a in plan.activities:
            old_a=prior_items.get(a.id)
            if not old_a:changes.append('增加「'+a.title+'」')
            elif any(old_a.get(k)!=a.model_dump(mode='json').get(k) for k in ('start','end','title','location','travel_mode')):
                if old_a['start']!=a.start.isoformat() or old_a['end']!=a.end.isoformat():
                    changes.append('「'+a.title+'」从 '+old_a['start'][11:16]+'—'+old_a['end'][11:16]+' 调整为 '+a.start.strftime('%H:%M')+'—'+a.end.strftime('%H:%M'))
                else:changes.append('调整「'+a.title+'」的地点或交通方式')
        changes+=['移除「'+a['title']+'」' for id,a in prior_items.items() if id not in {x.id for x in plan.activities}]
        if previous['costs']!=plan.model_dump(mode='json')['costs']:
            total=sum(c['unit_cents']*c['quantity'] for c in previous['costs'] if c['unit_cents'] is not None)
            changes.append(f'已列费用从 ¥{total/100:,.2f} 更新为 ¥{report["total_cents"]/100:,.2f}；未知项另列')
    reasons=[explain_issue(i,plan.model_dump(mode='json'),plan.requirements.model_dump(mode='json'),report) for i in after]
    outcome='baseline' if prior is None else 'mixed' if resolved and introduced else 'regressed' if introduced else 'improved' if resolved else 'unverified' if delta['downgraded_issues'] else 'unchanged'
    comparison_scope='requirements_changed' if prior and prior.get('previous_requirements') and prior['previous_requirements']!=plan.requirements.model_dump(mode='json') else 'same_requirements'
    if comparison_scope=='requirements_changed':
        delta['condition_change_issues']=delta['resolved_issues'];delta['resolved_issues']=[];resolved=0;outcome='requirements_changed'
    return dict(plan_version=plan.version,requirement_version=plan.requirement_version,action=action,comparison_scope=comparison_scope,
        before_issues=before_issues,after_issues=after_issues,**delta,outcome=outcome,before_count=len(before),net_reduction=len(before)-len(after),
        observations=observations,
        problems=[explain_issue(i,previous or plan.model_dump(mode='json'),(prior or {}).get('previous_requirements',plan.requirements.model_dump(mode='json')),prior) for i in before[:3]],changes=changes[:6],remaining=reasons[:3],resolved=max(0,resolved),introduced=introduced,
        remaining_count=len(after),unknown_count=sum(i['status']=='unknown' for i in report['issues']),
        before_total_cents=(prior or {}).get('total_cents'),total_cents=report['total_cents'],budget_cents=plan.requirements.budget_cents,status=report['status'],
        budget_verified=not any(i['code'] in ('BUDGET_EXCEEDED','PRICE_UNKNOWN','COST_MISSING') or i['code'].startswith('REPAIR_') for i in report['issues']))
