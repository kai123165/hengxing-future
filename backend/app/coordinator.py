import asyncio
from time import perf_counter
from .contracts import Requirements, WeatherQuery, ServiceQuery, Task, Cost
from .weather import weather_reply
from .store import uid, now
from .validator import validate
from .report import render, render_simple, build_map_data
from .errors import describe, ExecutionError

TERMINAL={'completed','waiting_user','failed','cancelled'}

class Coordinator:
    def __init__(self, store, supervisor, scheduler):
        self.store=store; self.supervisor=supervisor; self.scheduler=scheduler
        self.jobs={}; self.gates={}
    def start(self, run):
        gate=asyncio.Event(); gate.set(); self.gates[run['id']]=gate
        self.jobs[run['id']]=asyncio.create_task(self.execute(run['id']))
    def phase(self, id, status, node, summary):
        self.store.emit(id,'run.phase_changed',node,'running',summary,run_patch={'status':status})
    async def execute(self, id):
        run=self.store.get('runs',id)
        general=run.get('simple') and 'requests' in run.get('query',{})
        req=(ServiceQuery.model_validate(run['query']) if general else WeatherQuery.model_validate(run['query'])) if run.get('simple') else Requirements.model_validate(run['requirements'])
        from .observations import model_observer,counters,collect,snapshot as observation_snapshot
        round_counts=None
        def emit(*args,**kwargs):
            if round_counts is not None:collect(round_counts,args[0],kwargs)
            return self.store.emit(id,*args,**kwargs)
        observer_token=model_observer.set(emit)
        snap=run.get('platform_snapshot')
        from .platform import agent_context
        context_token=agent_context.set(next((a for a in (snap or {}).get('agents',[]) if a['id']=='planner' and a['enabled']),{}))
        try:
            emit('run.started','router','success','真实查询运行已启动',query_only=bool(run.get('simple')))
            planner='planner' if general or not run.get('simple') else 'router'
            self.phase(id,'planning',planner,'准备专项查询任务')
            if not run.get('simple') and req.destination_location:
                place=req.destination_location
                emit('destination.resolved','planner','success',f'已核实「{place.name}」位于{place.region}',destination_location=place.model_dump(mode='json'))
            tasks=await self.supervisor.query_dag(req) if general else [Task(task_id='weather',capability='weather',inputs={'kind':'weather_query',**req.model_dump(mode='json')},requirement_version=req.version)] if run.get('simple') else await self.supervisor.dag(req)
            if snap:
                if not run.get('simple'):
                    from .platform import compile_workflow
                    workflow=next(w for w in snap['workflows'] if w['id']==snap['settings']['workflow_id'])
                    tasks=compile_workflow(workflow,snap['workflows'],req)
                    if workflow['id']=='travel-default' and workflow['version']==1:
                        mapping={t.task_id:t.capability for t in tasks}
                        for t in tasks:t.dependencies=[mapping[d] for d in t.dependencies];t.task_id=mapping[t.task_id]
                for task in tasks:task.platform_snapshot=snap
                emit('platform.snapshot_used','scheduler','success','按已保存的团队与工作流版本执行',payload={'settings':snap['settings'],'agents':{a['id']:a['version'] for a in snap['agents']}})
            emit('task.succeeded',planner,'success','查询任务规划完成')
            for task in tasks:
                self.store.put('tasks',dict(id=id+':'+task.task_id,run_id=id,status='pending',**task.model_dump(exclude={'platform_snapshot'})))
                emit('task.planned',task.capability,'waiting','已规划，等待依赖与执行槽位',task_id=task.task_id)
            limit=min((snap or {}).get('settings',{}).get('global_concurrency',3),(snap or {}).get('settings',{}).get('run_concurrency',3))
            self.phase(id,'executing','scheduler',f'校验 DAG，按能力、权限与负载分派，本轮最多 {limit} 项并行')
            emit('task.started','engine','running','LangGraph 接收已分派任务')
            from .loop import MAX_BUDGET_OVERRUN_CENTS,reuse_queries,source_plan,continue_plan,guard_repair,recover_costs,repair_rank,fingerprint,strategy,loop_record,repair_summary
            repair_history=[]
            remaining,cached=reuse_queries(self.store,run,tasks,emit) if not run.get('simple') else (tasks,[])
            evidence=cached+await self.scheduler.run(remaining,req,run['tool_snapshot'],emit,id,self.gates[id],lambda:self.store.get('runs',id)['status']=='cancelled',self.store.put)
            from .weather_alerts import enrich as enrich_alerts
            from .weather_risk import analyze,query_notice
            has_weather=not run.get('simple') or any(r.get('tool')=='maps_weather' for e in evidence for r in e.get('values',{}).get('responses',[]))
            if has_weather:
                evidence+=await enrich_alerts(evidence,emit,req.weather_area if not run.get('simple') else req.city if isinstance(req,WeatherQuery) else None)
                risks=analyze(evidence,req if not run.get('simple') else None)
                count=len(risks['risks'])+len(risks['alerts'])
                emit('weather.risk_assessed','weather','success',f'天气检查完成，发现 {count} 项需关注的天气信号' if count else '已检查现有天气数据，缺失日期和预警状态另行保留',payload=risks)
            for e in evidence: self.store.put('evidence',dict(e,run_id=id))
            await self.gates[id].wait()
            emit('task.succeeded','engine','success','专项查询已完成')
            emit('task.succeeded','scheduler','success','查询调度结束，释放槽位')
            if run.get('simple'):
                if general:
                    from .queries import query_reply
                    self.phase(id,'synthesizing','planner','小序汇总各项查询结果')
                    text=await query_reply(self.supervisor.model,req,evidence,emit)
                else: text=weather_reply(req,evidence)
                notice=query_notice(evidence,req)
                if notice:text+='\n\n'+notice
                self.store.message(run['session_id'],'assistant',text)
                status='failed' if general and not any(e.get('source_type')=='real' for e in evidence) else 'completed'
                self.finish(id,status,'router','专项查询完成' if status=='completed' else '本次各项查询均未取得结果'); return
            from .contracts import Evidence
            ev=[Evidence.model_validate(e) for e in evidence]
            resume=source_plan(self.store,run)
            previous=continue_plan(resume,req,evidence);baseline=previous or (resume['plan'] if resume else None);report=run.get('retry_context');route_cache={};repair_attempts=[];seen=set();force_replan=False
            if resume:report={**resume['validation'],**(report or {}),'previous_requirements':resume['plan']['requirements']}
            if resume:emit('plan.continuing','planner','running','沿用已确认方案，先按新条件复核；仅修复未通过的部分' if previous else '交通证据已变化，保留固定事项与费用完整性重新编排',source_run_id=resume['run_id'],source_plan_id=resume['id'])
            from .quality import reconcile,ledger,audit
            from .journey_time import solve_with_fallback as solve_itinerary
            from .budget import apply_budget,budget_rank,prepare_budget,summarize,budget_change,budget_signature
            preflight = prepare_budget(req, ev)
            if req.transport_mode=='driving':
                from .driving import evidence_driving,long_drives,round_trip as driving_round_trip,duration_text
                from .contracts import Plan
                from .conflicts import build_question
                driving_journeys,driving_notes=evidence_driving(ev)
                if not driving_round_trip(driving_journeys):
                    plan=Plan(version=1,requirement_version=req.version,requirements=req,
                        summary='尚未取得可核实的往返自驾路线，本次不生成虚构的驾驶路书。',base='',activities=[],
                        costs=[Cost.model_validate(c) for c in preflight['necessary_costs']],transport=[],lodging_food=[],
                        weather_strategy='',unknowns=preflight['unknown'],checklist=[],driving_journeys=driving_journeys,
                        driving_query_notes=driving_notes,budget_preflight=preflight)
                    total=preflight['quoted_cents']+preflight['estimated_cents']
                    report={'status':'fail','total_cents':total,'remaining_cents':req.budget_cents-total,
                        'issues':[{'code':'DRIVING_ROUTE_MISSING','status':'fail','detail':'往返驾驶路线不完整，请检查起终点定位后重新查询。'}],
                        'budget_sources':summarize(plan.costs,req)}
                    pid=uid();self.store.put('plans',dict(id=pid,run_id=id,session_id=run['session_id'],
                        plan=plan.model_dump(mode='json'),validation=report,status='failed'))
                    latest=self.store.get('runs',id);latest.update(selected_plan_id=pid);self.store.put('runs',latest)
                    self.store.message(run['session_id'],'assistant','尚未取得可核实的往返自驾路线。请检查出发地和目的地的具体位置后重新规划；本次没有虚构驾驶时间或路线。',kind='negotiation',run_id=id)
                    emit('driving.route_unavailable','planner','failed','往返自驾路线不完整，已停止生成',repair_round=0,payload=report)
                    self.finish(id,'failed','planner','往返自驾路线不完整，未发布路书')
                    return
                excessive=long_drives(driving_journeys)
                if excessive:
                    details=[]
                    for journey in excessive:
                        details.append(f'{journey.origin} → {journey.destination} 的{"去程" if journey.direction=="outbound" else "返程"}驾驶约 {duration_text(journey.duration_seconds)}，已超过10小时')
                    plan=Plan(version=1,requirement_version=req.version,requirements=req,
                        summary='单程驾驶时间过长，先请确认增加天数或途中停留，不自动生成强行赶路的方案。',base='',activities=[],
                        costs=[Cost.model_validate(c) for c in preflight['necessary_costs']],transport=[],lodging_food=[],
                        weather_strategy='',unknowns=preflight['unknown'],checklist=[],driving_journeys=driving_journeys,
                        driving_query_notes=driving_notes,budget_preflight=preflight)
                    total=preflight['quoted_cents']+preflight['estimated_cents']
                    report={'status':'fail','total_cents':total,'remaining_cents':req.budget_cents-total,
                        'issues':[{'code':'DRIVING_SINGLE_LEG_TOO_LONG','status':'fail','detail':'；'.join(details)}],
                        'budget_sources':summarize(plan.costs,req)}
                    pid=uid();self.store.put('plans',dict(id=pid,run_id=id,session_id=run['session_id'],
                        plan=plan.model_dump(mode='json'),validation=report,status='driving_confirmation'))
                    question=dict(id=uid(),requirement_version=req.version,**build_question(report,plan,req,0))
                    latest=self.store.get('runs',id);latest.update(status='waiting_user',selected_plan_id=pid,question=question);self.store.put('runs',latest)
                    self.store.message(run['session_id'],'assistant',question['text'],kind='negotiation',run_id=id,question=question)
                    emit('driving.duration_confirmation','planner','failed',question['text'],repair_round=0,payload=report)
                    emit('user_input.required','planner','failed',question['text'],repair_round=0)
                    return

            async def search_economic_rail():
                nonlocal evidence,ev,preflight,previous,baseline
                task=Task(task_id='budget_rail',capability='traffic',requirement_version=req.version,
                    inputs={'budget_search':True,'rail_budget_cents':preflight['allocation']['rail_budget_cents']})
                task.platform_snapshot=snap
                self.phase(id,'executing','traffic','为住宿餐饮保留预算，补查经济车次和完整中转组合')
                before=sum(c['unit_cents']*c['quantity'] for c in preflight['necessary_costs']
                           if c['category']=='rail' and c['unit_cents'] is not None)
                try:
                    fresh=await self.scheduler.run([task],req,run['tool_snapshot'],emit,id,self.gates[id],
                        lambda:self.store.get('runs',id)['status']=='cancelled',self.store.put)
                except Exception as error:
                    emit('budget.search_incomplete','traffic','running','经济车次补查未完成，保留已查事实，不据此认定没有便宜车次',payload=describe(error))
                    return False
                for item in fresh:self.store.put('evidence',dict(item,run_id=id))
                replacement=[item for item in fresh if item.get('values',{}).get('railway')]
                if not replacement:return False
                # Retain old responses in storage for audit, but expose only the
                # latest recommendations to the planner and independent checks.
                retained=[]
                for item in evidence:
                    if 'railway' in item.get('values',{}):
                        if item.get('provider')=='railway-12306':continue
                        item={**item,'values':{k:v for k,v in item['values'].items() if k!='railway'}}
                    retained.append(item)
                evidence=retained+fresh;ev=[Evidence.model_validate(e) for e in evidence]
                preflight=prepare_budget(req,ev)
                after=sum(c['unit_cents']*c['quantity'] for c in preflight['necessary_costs']
                          if c['category']=='rail' and c['unit_cents'] is not None)
                complete=all(c['unit_cents'] is not None for c in preflight['necessary_costs'] if c['category']=='rail')
                emit('budget.transport_compared','traffic','success','已重新比较经济车次与完整往返费用',
                    payload={'before_cents':before,'after_cents':after if complete else None,
                             'saving_cents':before-after if complete else None,
                             'search':[item['values']['railway'].get('budget_search',{}) for item in replacement]})
                previous=continue_plan(resume,req,evidence)
                baseline=previous or (resume['plan'] if resume else None)
                return True

            rail_total=sum(c['unit_cents']*c['quantity'] for c in preflight['necessary_costs']
                           if c['category']=='rail' and c['unit_cents'] is not None)
            rail_searched=False
            if rail_total>preflight['allocation']['rail_budget_cents']:
                rail_searched=await search_economic_rail()
            emit('budget.preflight', 'planner', 'success', '合成前已核算必要开支及待核实金额',
                 quoted_cents=preflight['quoted_cents'], estimated_cents=preflight['estimated_cents'],
                 payload=preflight)
            rail_costs=[c for c in preflight['necessary_costs'] if c['category']=='rail']
            rail_total=sum(c['unit_cents']*c['quantity'] for c in rail_costs if c['unit_cents'] is not None)
            if rail_searched and rail_costs and all(c['unit_cents'] is not None for c in rail_costs) and rail_total>req.budget_cents:
                from .contracts import Plan
                from .railway import evidence_rail
                from .conflicts import build_question
                journeys,notes=evidence_rail(ev)
                plan=Plan(version=1,requirement_version=req.version,requirements=req,
                    summary='已查经济车次仍超过全程预算，先保留交通核算结果。',base='',activities=[],
                    costs=[Cost.model_validate(c) for c in preflight['necessary_costs']],transport=[],lodging_food=[],
                    weather_strategy='',unknowns=preflight['unknown'],checklist=[],rail_journeys=journeys,
                    rail_query_notes=notes,budget_preflight=preflight)
                total=preflight['quoted_cents']+preflight['estimated_cents']
                report={'status':'fail','total_cents':total,'remaining_cents':req.budget_cents-total,
                    'issues':[{'code':'BUDGET_EXCEEDED','status':'fail','detail':'经济车次补查后，已知必要开支仍超过全程预算'}],
                    'budget_sources':summarize(plan.costs,req),'budget_search':{'rail_cents':rail_total,
                        'searched':True,'scope':'queried_candidates','unknown':preflight['unknown']}}
                pid=uid();self.store.put('plans',dict(id=pid,run_id=id,session_id=run['session_id'],
                    plan=plan.model_dump(mode='json'),validation=report,status='budget_blocked'))
                question=dict(id=uid(),requirement_version=req.version,**build_question(report,plan,req,0,business_only=True))
                latest=self.store.get('runs',id);latest.update(status='waiting_user',selected_plan_id=pid,question=question);self.store.put('runs',latest)
                self.store.message(run['session_id'],'assistant',question['text'],kind='negotiation',run_id=id,question=question)
                emit('budget.search_exhausted','planner','failed','已查经济车次仍超预算，停止重复生成同价方案',payload=report['budget_search'])
                emit('user_input.required','planner','failed',question['text'],repair_round=0)
                return
            last_version=(snap or {}).get('settings',{}).get('repair_rounds',3)+1
            round_counts=None
            best=None
            lodging_tried=set()
            economic_candidates_queried=False
            prior_budget_plan=None
            for version in range(1,last_version+3):
                if version>last_version:
                    if (not best or best[1]['total_cents']-req.budget_cents<=MAX_BUDGET_OVERRUN_CENTS
                        or not any(i['code']=='BUDGET_EXCEEDED' and i['status']=='fail' for i in best[1]['issues'])):
                        break
                await self.gates[id].wait()
                if round_counts is None:round_counts=counters();round_started=perf_counter()
                queried_now=False
                if version>1 and not economic_candidates_queried and any(i['code']=='BUDGET_EXCEEDED' and i['status']=='fail' for i in (report or {}).get('issues',[])):
                    economic_candidates_queried=True;queried_now=True
                    from .contracts import QueryRequest
                    self.phase(id,'executing','planner','预算未满足，立即补查经济住宿、餐饮和市内交通')
                    question=f'从{req.origin}到{req.destination}，{req.departure}至{req.returning}，{req.people}人、{req.rooms}间房，全程总预算{req.budget_cents/100:.2f}元。开支控制目标（不是查询报价）：'+str(preflight['allocation']['items'])
                    queries=ServiceQuery(requests=[
                        QueryRequest(capability='hotel',question=question+'查找交通方便的经济住宿替代候选，比较位置和总费用口径；房价房态缺失时明确说明。'),
                        QueryRequest(capability='food',question=question+'查找活动区域附近的平价餐饮替代候选，说明人均消费依据。'),
                        QueryRequest(capability='traffic',question=question+('比较酒店、景点与餐饮区域之间的自驾和步行路线，优先顺路、少折返并核对停车。' if req.transport_mode=='driving' else '比较到站接驳和活动动线中的地铁公交方案，寻找减少打车和折返的替代路线。')),
                    ])
                    tasks=await self.supervisor.query_dag(queries)
                    for task in tasks:
                        task.task_id='budget_saving_'+task.task_id;task.platform_snapshot=snap
                    additional=await self.scheduler.run(tasks,queries,run['tool_snapshot'],emit,id,self.gates[id],
                        lambda:self.store.get('runs',id)['status']=='cancelled',self.store.put)
                    for item in additional:
                        evidence.append(item);ev.append(Evidence.model_validate(item))
                        self.store.put('evidence',dict(item,run_id=id))
                    preflight = prepare_budget(req, ev)
                    emit('budget.alternatives_queried','planner','success','经济替代候选已补查，重新比较完整费用',overrun_limit_cents=MAX_BUDGET_OVERRUN_CENTS)
                replan=version>=last_version or force_replan or queried_now
                family,action=strategy(report or {},repair_attempts) if previous else ('initial','生成首版方案并核对')
                if replan:action='改用完整重新编排，保留固定事项和完整费用'
                if version==1 and previous:action='保留原方案，按已确认的新条件重新核验'
                summary='局部修复未通过，小序按原条件重新编排全部行程' if replan else f'合成方案 v{version}，保留原硬约束' if version==1 else '小序根据具体冲突自行调整活动与费用'
                self.phase(id,'synthesizing' if version==1 else 'repairing','planner',summary)
                if version>1: emit('repair.started','planner','running',summary,repair_round=version-1,plan_version=version,repair_strategy='replan' if replan else 'patch')
                try:
                    if version==1 and previous:
                        from .contracts import Plan
                        plan=Plan.model_validate(previous);plan.version=version
                    else:plan=await self.supervisor.plan(req,evidence,version,None if replan else previous,{**(report or {}),'budget_preflight':preflight})
                except ExecutionError as exc:
                    if exc.code!='PLAN_FORMAT_INVALID':raise
                    emit('plan.format_rejected','planner','running','方案格式自动校正未通过，保留原条件与已查询结果',plan_version=version,payload=exc.diagnostic)
                    if not previous:raise
                    report={**report,'format_failures':[*report.get('format_failures',[]),{'plan_version':version,**(exc.diagnostic or {})}]}
                    if replan:break
                    emit('repair.started','planner','running','局部修复格式异常，自动切换完整重新编排',plan_version=version,repair_round=version-1,repair_strategy='replan')
                    self.phase(id,'repairing','planner','小序保留查询结果，按原条件重新编排')
                    try:
                        plan=await self.supervisor.plan(req,evidence,version,None,{**report,'budget_preflight':preflight})
                    except ExecutionError as fallback:
                        if fallback.code!='PLAN_FORMAT_INVALID':raise
                        emit('plan.format_rejected','planner','running','重新编排格式仍未通过，保留上次具体检查结果',plan_version=version,payload=fallback.diagnostic)
                        continue
                from .places import resolve_places,lodging_alternative
                from .opening_hours import attach_windows
                from .local_routes import enrich,travel_matrix

                async def routes_for(candidate):
                    async def remember(items):
                        existing={item.id for item in ev}
                        for item in items:
                            if item.id not in existing:
                                ev.append(item);evidence.append(item.model_dump(mode='json'));existing.add(item.id)
                                self.store.put('evidence',dict(**item.model_dump(mode='json'),run_id=id))
                    await remember(await enrich(candidate,run['tool_snapshot'],self.scheduler.engine.gateway,emit,route_cache))
                    matrix,matrix_evidence=await travel_matrix(candidate,run['tool_snapshot'],self.scheduler.engine.gateway,emit,route_cache)
                    await remember(matrix_evidence)
                    await self.gates[id].wait()
                    return matrix

                plan=resolve_places(plan,ev)
                from .journey_time import normalize as normalize_journey
                plan=normalize_journey(plan,req)
                if plan.time_skeleton:
                    emit('schedule.skeleton_built','planner','success','已按真实抵达与离开时间建立连续排程骨架',payload=plan.time_skeleton)
                if plan.budget_preflight:
                    plan=apply_budget(plan,req,preflight)
                candidate=plan.model_copy(deep=True) if plan.budget_preflight else None
                self.phase(id,'routing','planner','查询逐段高德路线与接驳耗时')
                routes=await routes_for(plan)
                if plan.version!=version: raise ValueError('PLAN_VERSION_MISMATCH')
                prior_report=report
                plan,fact_changes=reconcile(plan,ev)
                plan=attach_windows(plan,ev)
                self.phase(id,'synthesizing','planner','按'+('往返自驾' if req.transport_mode=='driving' else '车次')+'、接驳、开放时间与预算统一求解活动顺序和时段')
                plan=await asyncio.to_thread(solve_itinerary,plan,req,routes)
                emit('schedule.solved','planner','success' if plan.computation['status'] in ('OPTIMAL','FEASIBLE') else 'running',
                     '行程时间与费用已计算' if plan.computation['status'] in ('OPTIMAL','FEASIBLE') else '本轮约束尚未满足，携带计算结果继续调整候选',
                     plan_version=version,payload=plan.computation)
                self.phase(id,'validating','validator','独立检查预算、时间、证据和硬约束')
                report=validate(plan,req,ev)
                report=guard_repair(plan,baseline,report)
                route_missing=any(issue['code']=='SCHEDULE_DATA_MISSING' for issue in report['issues'])
                if candidate and len(lodging_tried)<2 and not any(issue['code']=='WEATHER_EXTREME_ALERT' for issue in report['issues']):
                    alternative=lodging_alternative(candidate,ev,preflight,route_missing=route_missing)
                    if alternative and alternative.base not in lodging_tried:
                        lodging_tried.add(alternative.base)
                        self.phase(id,'routing','planner','比较另一家已查住宿的报价与接驳')
                        alternative=apply_budget(normalize_journey(resolve_places(alternative,ev),req),req,preflight)
                        other_routes=await routes_for(alternative)
                        alternative,other_changes=reconcile(alternative,ev)
                        alternative=attach_windows(alternative,ev)
                        alternative=await asyncio.to_thread(solve_itinerary,alternative,req,other_routes)
                        other_report=guard_repair(alternative,baseline,validate(alternative,req,ev))
                        preferred=budget_rank(alternative,other_report)<budget_rank(plan,report)
                        emit('budget.candidates_compared','validator','success','已比较两套住宿的费用及可行性',
                             plan_version=version,chosen=alternative.base if preferred else plan.base,
                             payload=[{'base':p.base,'status':r['status'],**summarize(p.costs,req)}
                                      for p,r in ((plan,report),(alternative,other_report))])
                        if preferred:
                            fact_changes.append({'field':'base','action':'compare_lodging','before':plan.base,'after':alternative.base})
                            plan,report,routes=alternative,other_report,other_routes
                            fact_changes.extend(other_changes)
                rejected_costs=[issue for issue in report['issues'] if issue['code'] in (
                    'COST_QUANTITY','REPAIR_COST_REMOVED','REPAIR_PRICE_UNKNOWN','REPAIR_PRICE_UNSUPPORTED')]
                if rejected_costs:
                    revised,cost_changes=recover_costs(plan,baseline,report,req)
                    if cost_changes:
                        plan,corrected_text=reconcile(revised,ev)
                        plan=await asyncio.to_thread(solve_itinerary,plan,req,routes)
                        fact_changes.extend([*cost_changes,*corrected_text])
                        report=guard_repair(plan,baseline,validate(plan,req,ev))
                        emit('repair.cost_recalculated','validator','running','已撤回无法核实的费用修改，并按原人数和房间数重新计算',
                            plan_version=version,payload=rejected_costs)
                if baseline is None:baseline=plan.model_dump(mode='json')
                if prior_budget_plan is not None:
                    comparison=budget_change(prior_budget_plan,plan)
                    unchanged=budget_signature(prior_budget_plan)==budget_signature(plan)
                    emit('budget.repair_compared','validator','running' if unchanged else 'success',
                         '必要开支没有降低，不能算作预算压缩成功' if unchanged else '已逐类核对本轮费用替换与节省',
                         plan_version=version,payload={**comparison,'necessary_costs_unchanged':unchanged})
                prior_budget_plan=plan.model_copy(deep=True)
                cycle=loop_record(plan,report,prior_report,previous,action,observation_snapshot(round_counts,perf_counter()-round_started))
                repair_history.append(cycle)
                quality={'facts':ledger(plan,ev),'computation':plan.computation,'repair':audit(prior_report,plan,report,fact_changes,previous)}
                quality.update(run_id=id,branches=[e for e in self.store.events(id) if e['event_type']=='workflow.branch_decided'])
                quality['repair'].update(resolved=cycle['resolved'],introduced=cycle['introduced'],loop=cycle,history=list(repair_history),summary=repair_summary(repair_history))
                emit('repair.cycle_checked','validator','failed' if report['status']=='fail' else 'success','本轮修复已复核',plan_version=plan.version,repair_record=cycle,repair_summary=repair_summary(repair_history))
                round_counts=None
                pid=uid(); self.store.put('plans',dict(id=pid,run_id=id,session_id=run['session_id'],plan=plan.model_dump(mode='json'),validation=report,quality=quality,status='rejected' if report['status']=='fail' else 'estimated_draft' if report['status']=='unknown' else 'verified'))
                emit('quality.checked','validator','failed' if report['status']=='fail' else 'success','已核对关键事实与用户偏好，保存本轮修复对照',plan_version=plan.version,payload=quality['repair'])
                emit('validation.completed','validator','failed' if report['status']=='fail' else 'success',f'方案 v{version}：{report["status"]}，已知费用 ¥{report["total_cents"]/100:.2f}',plan_version=version,repair_round=version-1,payload=report)
                if report['status']!='fail':
                    self.phase(id,'rendering','output','从同一方案生成完整版、简化版与行程地图')
                    record=self.store.get('plans',pid)
                    record.update(
                        markdown=render(plan,report,ev),
                        simple_markdown=render_simple(plan,report,ev),
                        map_data=build_map_data(plan,report,ev),
                        document_format_version=7
                    )
                    self.store.put('plans',record)
                    from .knowledge import city_introduction
                    intro=city_introduction(req.destination_location.city if req.destination_location else req.destination)
                    pricing=report.get('budget_sources') or {}
                    note='住宿或其他部分费用待核实，预算明细已单列。' if pricing.get('unknown') else ''
                    lead='已生成基础路书。部分接驳和活动尚待核实，未发布其具体执行时间。' if plan.time_skeleton.get('partial') else '完整版、简化版和行程地图已生成。'
                    self.store.message(run['session_id'],'assistant',lead+note+intro['text'],kind='report',plan_id=pid,city_knowledge=intro['records'])
                    emit('report.ready','output','success','路书可读取',plan_id=pid,run_patch={'selected_plan_id':pid})
                    self.finish(id,'completed','output','本轮完成'); return
                if any(i['code']=='WEATHER_EXTREME_ALERT' for i in report['issues']):break
                if best is None or repair_rank(report)<repair_rank(best[1]):
                    best=(plan,report,pid)
                signature=fingerprint(plan);force_replan=signature in seen;seen.add(signature)
                if force_replan:emit('repair.repeated','planner','running','检测到活动和费用重复，下一轮切换完整重新编排',plan_version=version)
                if (plan.budget_preflight and economic_candidates_queried and version>=3
                    and any(i['code']=='BUDGET_EXCEEDED' and i['status']=='fail' for i in report['issues'])
                    and preflight['quoted_cents']+preflight['estimated_cents']>req.budget_cents
                    and all(i['code']!='WEATHER_EXTREME_ALERT' for i in report['issues'])):
                    emit('budget.search_exhausted','planner','failed',
                         '补查后已知必要开支仍超过预算，停止重复改写游览方案',
                         payload={'necessary_cents':preflight['quoted_cents']+preflight['estimated_cents'],
                                  'budget_cents':req.budget_cents,'unknown':preflight['unknown']})
                    break
                from .repair import repair_context
                repair_attempts.append({'plan_version':version,'strategy':action,'strategy_family':family,'fingerprint':signature,'resolved':cycle['resolved'],'introduced':cycle['introduced'],
                    'unresolved':[{'code':i['code'],'detail':i['detail']} for i in report['issues'] if i['status']=='fail'],
                    'reverted_cost_edits':rejected_costs})
                checkpoint,checkpoint_report,checkpoint_id=best
                if checkpoint_id!=pid and repair_rank(report)>repair_rank(checkpoint_report):
                    emit('repair.rolled_back','planner','running',f'本轮方案引入了更多冲突或增加了预算缺口，退回方案 v{checkpoint.version} 继续修复',
                        plan_version=version,checkpoint_version=checkpoint.version)
                previous=checkpoint.model_dump(mode='json')
                report=repair_context(checkpoint_report,checkpoint,req,repair_attempts.copy(),evidence)
                if version<last_version+2:emit('repair.strategy_selected','planner','running',report['strategy'],repair_round=version)
            if best and not any(i['code']=='WEATHER_EXTREME_ALERT' for i in report['issues']):
                plan,report,pid=best
            failure_codes={i['code'] for i in report['issues'] if i['status']=='fail'}
            if plan.budget_preflight and failure_codes=={'SCHEDULE_DATA_MISSING'}:
                from .report import render_pending_routes
                self.phase(id,'rendering','output','保留已查'+('往返自驾路线' if req.transport_mode=='driving' else '车次')+'和费用，生成完整版、简化版与行程地图草案')
                record=self.store.get('plans',pid)
                record.update(status='partial_draft',document_format_version=7,markdown=render_pending_routes(plan,report),
                    simple_markdown=render_simple(plan,report,ev),map_data=build_map_data(plan,report,ev))
                self.store.put('plans',record)
                self.store.message(run['session_id'],'assistant','已整理接驳待核实草案。已查'+('往返自驾路线' if req.transport_mode=='driving' else '车次')+'和费用可先查看，缺少的路段已单独列出。',
                    kind='report',plan_id=pid)
                emit('report.ready','output','success','接驳待核实草案可读取',plan_id=pid,run_patch={'selected_plan_id':pid})
                self.finish(id,'completed','output','已保留核对草案，接驳尚待确认')
                return
            if (failure_codes=={'BUDGET_EXCEEDED'}
                and report['total_cents']-req.budget_cents<=MAX_BUDGET_OVERRUN_CENTS):
                report={**report,'budget_overrun':True}
                self.phase(id,'rendering','output','生成带预算差额提醒的完整版、简化版与行程地图')
                record=self.store.get('plans',pid)
                record.update(validation=report,status='estimated_draft',document_format_version=7,markdown=render(plan,report,ev),
                    simple_markdown=render_simple(plan,report,ev),map_data=build_map_data(plan,report,ev))
                self.store.put('plans',record)
                over=(report['total_cents']-req.budget_cents)/100
                self.store.message(run['session_id'],'assistant',f'路书已生成。按当前已列费用计算，比预算高 ¥{over:,.2f}。',
                    kind='report',plan_id=pid)
                emit('report.ready','output','success','路书可读取，已标注预算差额',plan_id=pid,run_patch={'selected_plan_id':pid})
                self.finish(id,'completed','output','路书已生成，预算差额已提醒')
                return
            from .conflicts import build_question
            decision=build_question(report,plan,req,len(repair_attempts)-1,business_only=True)
            if not decision['conflicts']:
                from .conflicts import explain_issue
                failures=[i for i in report['issues'] if i['status']=='fail']
                reasons=list(dict.fromkeys(explain_issue(i,plan.model_dump(mode='json'),req.model_dump(mode='json'),report) for i in failures))
                detail='\n'.join(f'{n+1}. {reason}' for n,reason in enumerate(reasons[:3]))
                message='本轮路书未生成，自动修复后仍有未完成的方案检查：\n\n'+detail+'\n\n已保留出行条件和查询结果，无需为这些内部排程或校验问题修改预算、日期。'
                failure=dict(code='PLAN_VALIDATION_FAILED',message=message,node='planner',task_id=None,tool=None,diagnostic={'plan_version':plan.version,'issues':failures})
                latest=self.store.get('runs',id);latest['failure']=failure;self.store.put('runs',latest)
                self.store.message(run['session_id'],'assistant',message)
                emit('plan.repair_exhausted','planner','failed',message,error_code=failure['code'],plan_version=plan.version,payload=failure['diagnostic'])
                self.finish(id,'failed','planner','自动修复后仍未通过方案检查，具体原因已返回对话');return
            question=dict(id=uid(),requirement_version=req.version,**decision)
            latest=self.store.get('runs',id); latest['question']=question; latest['status']='waiting_user'; latest['selected_plan_id']=pid; self.store.put('runs',latest)
            self.store.message(run['session_id'],'assistant',question['text'],kind='negotiation',run_id=id,question=question)
            emit('user_input.required','planner','failed',question['text'],repair_round=version-1)
        except asyncio.CancelledError:
            if self.store.get('runs',id)['status']!='cancelled': self.finish(id,'cancelled','scheduler','运行中断，未生成新路书')
        except Exception as exc:
            failure=describe(exc)
            current=self.store.get('runs',id);current['failure']=failure;self.store.put('runs',current)
            roles={'traffic':'交通','hotel':'住宿','weather':'天气','spots':'景点','food':'餐饮'}
            prefix=roles.get(failure.get('node'),'信息' if run.get('simple') else '行程')+'查询未完成：'
            self.store.message(run['session_id'],'assistant',prefix+failure['message']+(' 请调整查询条件或重试。' if run.get('simple') else ' 本次没有发布新路书。'))
            self.store.emit(id,'run.failed',failure.get('node') or 'scheduler','failed',prefix+failure['message'],error_code=failure['code'],run_patch={'status':'failed','failure':failure})
        finally:
            model_observer.reset(observer_token)
            agent_context.reset(context_token)
            self.jobs.pop(id,None); self.gates.pop(id,None)
    def finish(self,id,status,node,summary):
        metrics=None
        if status in ('completed','failed'):
            import json
            from datetime import datetime
            run=self.store.get('runs',id)
            records=[json.loads(r[0]) for r in self.store.db.execute("SELECT data FROM records WHERE kind='plans' AND json_extract(data,'$.run_id')=?",(id,))]
            events=self.store.events(id)
            metrics={'evaluation_scope':'runtime_observations','plan_versions':len(records),'tool_calls':sum(e['event_type']=='tool.started' for e in events),
                'user_decisions':sum(e['event_type']=='user_input.required' for e in events),'elapsed_seconds':round((datetime.fromisoformat(now())-datetime.fromisoformat(run['created_at'])).total_seconds(),3),
                'generated':status=='completed' and bool(records),'model_token_usage':None}
            from .observations import counters,collect,snapshot as observation_snapshot
            counts=counters()
            for event in events:collect(counts,event['event_type'],event)
            observed=observation_snapshot(counts,metrics['elapsed_seconds'])
            metrics.update(model_calls=observed['model_calls'],model_token_usage=observed['token_usage'],token_usage_complete=observed['token_usage_complete'])
            latest=next((record for record in records if record['id']==run.get('selected_plan_id')),None)
            if latest is None:
                latest=max(records,key=lambda r:r['plan']['version'],default=None)
            if latest:metrics['repair_summary']=latest.get('quality',{}).get('repair',{}).get('summary')
        patch={'status':status}
        if metrics is not None:patch['quality_metrics']=metrics
        self.store.emit(id,'run.'+status,node,'failed' if status=='failed' else 'success',summary,run_patch=patch)
    async def command(self,id,action):
        run=self.store.get('runs',id)
        if run['status'] in TERMINAL: raise ValueError('运行已结束或等待用户')
        if action=='cancel':
            self.finish(id,'cancelled','scheduler','用户取消任务，停止新分派')
            self.gates[id].set(); self.jobs[id].cancel()
            self.store.message(run['session_id'],'assistant','任务已取消，已保留执行历史。')
        elif action=='pause':
            if run['status']=='paused': raise ValueError('运行已经暂停')
            run['resume_status']=run['status']; run['status']='paused'; self.store.put('runs',run); self.gates[id].clear()
            await self.scheduler.registry.pool.wake()
            self.store.emit(id,'run.paused','scheduler','waiting','暂停后续分派；在途调用可能仍完成')
        elif action=='resume':
            if run['status']!='paused': raise ValueError('只有暂停运行可以继续')
            run['status']=run.get('resume_status','executing'); self.store.put('runs',run); self.gates[id].set()
            await self.scheduler.registry.pool.wake()
            self.store.emit(id,'run.resumed','scheduler','running','继续分派')
        else: raise ValueError('未知命令')
