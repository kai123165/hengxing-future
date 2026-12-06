"""Model-backed paired probes over immutable recorded evidence, without live MCP calls."""
import asyncio
from copy import deepcopy
import json
import os
from time import perf_counter

from mcp.types import CallToolResult

from .contracts import Plan,Evidence
from .evolution import policy_scope,PolicyDraft,create_policy,engine_signature,judge_pairs,retain_feedback,PROTOCOL
from .planning_runtime import digest,PlanningRuntime,current_runtime
from .store import uid,now


def environment(store=None):
    # No credentials or credential-bearing URLs are written to evaluation records.
    result={'model':os.getenv('MODEL_NAME',''),'endpoint_hash':digest(os.getenv('MODEL_BASE_URL','')),
            'thinking':os.getenv('MODEL_THINKING',''),'max_tokens':os.getenv('MODEL_MAX_TOKENS','12288')}
    if store:
        planner=next((a for a in store.list('platform_agents') if a['id']=='planner'),{})
        result['planner_hash']=digest(planner)
    return result


def request_key(name,args):
    return digest([name,{k:v.removesuffix('市') if k in ('city','cityd') and isinstance(v,str) else v for k,v in args.items()}])


class RecordedGateway:
    def __init__(self,evidence):
        self.responses={};self.reads=0;self.missing=0
        for item in evidence:
            values=item.values
            for row in values.get('responses',[]) or [values]:
                if row.get('tool') and row.get('arguments') is not None:
                    self.responses[request_key(row['tool'],row['arguments'])]=row.get('result',{})

    async def call(self,configs,call,emit,domain):
        from .adapters import check_tool_result
        self.reads+=1
        key=request_key(call['name'],call['arguments'])
        if key not in self.responses:
            self.missing+=1
            raise RuntimeError('REPLAY_EVIDENCE_MISSING')
        result=CallToolResult.model_validate(deepcopy(self.responses[key]))
        check_tool_result(result)
        return result


async def probe(case,policy,model):
    case=deepcopy(case)
    from .supervisor import Supervisor
    from .platform import agent_scope
    from .observations import model_observer,counters,collect,snapshot
    from .places import resolve_places
    from .journey_time import normalize
    from .budget import prepare_budget,apply_budget
    from .itinerary_policy import add_meal_candidates
    from .local_routes import enrich,travel_matrix
    from .opening_hours import attach_windows
    from .validator import validate
    from .quality import reconcile
    from .loop import guard_repair,issue_delta,issue_snapshots
    from .repair import repair_context
    from .semantic_review import review,merge
    from .acceptance import attach

    counts=counters();trace=[]
    def emit(kind,node,status,summary,**payload):
        collect(counts,kind,payload)
        trace.append(dict(event_type=kind,node=node,summary=summary,**payload))
    observer=model_observer.set(emit);runtime=PlanningRuntime(emit);runtime_token=current_runtime.set(runtime)
    started=perf_counter();gateway=RecordedGateway([])
    try:
        previous=Plan.model_validate(case['plan']);req=previous.requirements
        evidence=[Evidence.model_validate(e) for e in case['evidence']]
        gateway=RecordedGateway(evidence);configs=case['tool_snapshot'];cache={}
        original=validate(previous,req,evidence)
        diagnostic=repair_context(original,previous,req,[],evidence)
        diagnostic['prior_semantic_findings']=case['validation'].get('semantic_review')
        preflight=prepare_budget(req,evidence);diagnostic['budget_preflight']=preflight
        supervisor=Supervisor(model)
        with agent_scope(case['planner']),policy_scope(policy):
            plan=await supervisor.plan(req,[e.model_dump(mode='json') for e in evidence],1,previous.model_dump(mode='json'),diagnostic)
            plan=add_meal_candidates(apply_budget(normalize(resolve_places(plan,evidence),req),req,preflight),req)
            evidence.extend(await enrich(plan,configs,gateway,emit,cache))
            plan,changes=reconcile(attach_windows(plan,evidence),evidence)
            solved=await runtime.solve(plan,req)
            report=validate(solved,req,evidence)
            route_failures=[i for i in report['issues'] if i['status']=='fail' and not i['code'].startswith(('BUDGET_','COST_','REPAIR_PRICE','REPAIR_COST'))]
            if route_failures:
                arcs,extra=await travel_matrix(plan,configs,gateway,emit,cache)
                evidence.extend(extra)
                solved=await runtime.solve(attach_windows(plan,evidence),req,arcs)
            plan=solved;report=guard_repair(plan,case['plan'],validate(plan,req,evidence))
            if report['status']!='fail':
                plan=await supervisor.write_roadbook(plan,evidence,report)
                plan,_=reconcile(plan,evidence)
                report=guard_repair(plan,case['plan'],validate(plan,req,evidence))
            if any(i['status']=='fail' and (i['code'].startswith(('SCHEDULE_','RAIL_','DRIVING_')) or i['code'] in ('TIME_OVERLAP','TRANSFER_BUFFER_SHORT')) for i in report['issues']):
                semantic={'status':'unknown','summary':'物理排程未通过','issues':[],'evidence_level':'deferred'}
            else:
                # The reviewer receives no candidate policy instructions.
                with agent_scope({}),policy_scope(None):
                    semantic=await review(model,plan,req,report)
            report=attach(plan,req,merge(report,semantic))
        observed=snapshot(counts,perf_counter()-started)
        delta=issue_delta(issue_snapshots(original,case['plan']),issue_snapshots(report,plan.model_dump(mode='json')))
        metrics=dict(elapsed_seconds=observed['elapsed_seconds'],failures=sum(i['status']=='fail' for i in report['issues']),
            unknowns=sum(i['status']=='unknown' for i in report['issues']),warnings=sum(i['status']=='warn' for i in report['issues'])+sum(i['status']=='warn' for i in semantic.get('issues',[])),
            semantic_severity={'pass':0,'warn':1,'unknown':2,'fail':3}[semantic['status']],downgraded=len(delta['downgraded_issues']),
            tokens=observed['token_usage']['total_tokens'] if observed['token_usage_complete'] else None,model_calls=observed['model_calls'],
            replay_requests=gateway.reads,unavailable_requests=gateway.missing,external_tool_calls=0)
        return dict(metrics=metrics,plan=plan.model_dump(mode='json'),validation=report,trace=trace,
            conditions_hash=digest([case['content_hash'],case['planner'],environment(),PROTOCOL,engine_signature()]))
    except Exception as error:
        from .errors import ExecutionError,describe
        if not isinstance(error,ExecutionError) or error.code not in ('PLAN_FORMAT_INVALID','NARRATIVE_FORMAT_INVALID'):raise
        observed=snapshot(counts,perf_counter()-started)
        failure=describe(error)
        metrics=dict(execution_failed=True,elapsed_seconds=observed['elapsed_seconds'],failures=1,unknowns=None,warnings=None,
            semantic_severity=3,downgraded=0,tokens=observed['token_usage']['total_tokens'] if observed['token_usage_complete'] else None,
            model_calls=observed['model_calls'],replay_requests=gateway.reads,unavailable_requests=gateway.missing,external_tool_calls=0)
        return dict(metrics=metrics,plan=None,validation={'status':'fail','issues':[{'status':'fail','code':error.code,'detail':failure['message']}]},
            failure=failure,diagnostic=error.diagnostic,trace=trace,
            conditions_hash=digest([case['content_hash'],case['planner'],environment(),PROTOCOL,engine_signature()]))
    finally:
        current_runtime.reset(runtime_token);model_observer.reset(observer)


class EvolutionLab:
    def __init__(self,store,model,wait_idle=None):
        self.store=store;self.model=model;self.wait_idle=wait_idle;self.jobs={}

    def submit(self,kind,arguments):
        record=dict(id=uid(),kind=kind,arguments=arguments,status='queued',created_at=now(),completed_trials=0)
        self.store.put('evolution_jobs',record)
        self.jobs[record['id']]=asyncio.create_task(self._work(record))
        return record

    async def _work(self,job):
        try:
            job['status']='running';self.store.put('evolution_jobs',job)
            if self.wait_idle:await self.wait_idle()
            options={k:v for k,v in job['arguments'].items()
                     if k not in ('auto_chain','auto_promote','expected_active_id','auto_id')}
            if job['kind']=='propose':
                result=await self.propose(**options);job['policy_id']=result['id']
                chain=job['arguments'].get('auto_chain')
                if chain:
                    chained=self.submit('evaluate',dict(policy_id=result['id'],case_ids=chain['case_ids'],
                        repeats=chain.get('repeats',2),auto_promote=chain.get('auto_promote',False),
                        expected_active_id=chain.get('expected_active_id'),auto_id=chain.get('auto_id')))
                    job['evaluation_id']=chained['id'];job['auto_chained']=True
                    self._auto_update(job,dict(status='evaluating',job_id=job['id']))
            else:
                result=await self.evaluate(job,**options);job['evaluation_id']=result['id']
                if job['arguments'].get('auto_promote'):
                    job['auto_promotion']=self._auto_promote(job,result)
                else:
                    self._auto_update(job,dict(status='evaluated',job_id=job['id']))
            job.update(status='completed',finished_at=now())
        except asyncio.CancelledError:
            job.update(status='cancelled',finished_at=now())
            self._auto_update(job,dict(status='cancelled',job_id=job['id']))
            raise
        except Exception as error:
            from .errors import describe
            job.update(status='failed',error=describe(error),finished_at=now())
            self._auto_update(job,dict(status='failed',job_id=job['id'],error=describe(error)))
        finally:
            self.store.put('evolution_jobs',job);self.jobs.pop(job['id'],None)

    def _auto_update(self,job,update):
        auto_id=job['arguments'].get('auto_id') or (job['arguments'].get('auto_chain') or {}).get('auto_id')
        if not auto_id:return
        try:record=self.store.get('evolution_auto_runs',auto_id)
        except KeyError:return
        record.update({k:v for k,v in update.items() if v is not None})
        if job.get('evaluation_id'):record['evaluation_id']=job['evaluation_id']
        self.store.put('evolution_auto_runs',record)

    def _auto_promote(self,job,result):
        from .evolution import promote
        try:
            expected=job['arguments'].get('expected_active_id')
            if not expected:raise ValueError('缺少对照时的当前策略版本')
            deployment=promote(self.store,job['arguments']['policy_id'],result['id'],expected)
            outcome=dict(status='promoted',deployment=deployment)
        except ValueError as error:
            outcome=dict(status='rejected',reason=str(error),verdict=result.get('verdict'))
        update={k:outcome[k] for k in ('status','reason','deployment') if k in outcome}
        update.update(job_id=job['id'],evaluation_id=job.get('evaluation_id'))
        self._auto_update(job,update)
        return outcome

    async def propose(self,parent_id,case_ids):
        parent=self.store.get('execution_policies',parent_id)
        cases=[self.store.get('evolution_cases',id) for id in case_ids]
        if not cases or any(c['split']!='development' for c in cases):raise ValueError('仅允许读取开发案例提出策略')
        if len({(c['transport_mode'],c['data_scope']) for c in cases})!=1:raise ValueError('开发案例范围不同')
        if parent['transport_mode'] not in ('any',cases[0]['transport_mode']) or parent['data_scope'] not in ('any',cases[0]['data_scope']):raise ValueError('父策略与开发案例范围不同')
        records=[{'case_id':c['id'],'requirements':c['requirements'],'plan':c['plan'],'validation':c['validation'],'trajectory':c['trajectory']} for c in cases]
        lessons=[lesson for lesson in self.store.list('policy_lessons')
                 if (lesson['transport_mode'],lesson['data_scope'])==(cases[0]['transport_mode'],cases[0]['data_scope'])][:3]
        from .platform import agent_scope
        if self.wait_idle:await self.wait_idle()
        with agent_scope({}),policy_scope(None):
            raw=await self.model.json(
                '你是执行策略改进研究员。根据开发案例的实际轨迹提出一个可执行策略候选，解释根因、适用及不适用条件、无效尝试。'
                '只修改主规划、局部修复、正文三个阶段的指导方法，不修改模型、用户要求、验收器、真实资源或程序代码。'
                '不能将某城市的价格、车次或日期当成通用经验；不得声称尚未试跑的策略已有效。留出案例不可访问。'
                '候选要能在相同输入下与父策略进行真实执行对照，并兼顾结果、未知项、耗时和调用量。返回JSON：'+str(PolicyDraft.model_json_schema()),
                {'parent':parent['spec'],'development_records':records,'prior_development_trials':lessons},max_tokens=5000)
        return create_policy(self.store,parent_id,raw,case_ids,lesson_ids=[lesson['id'] for lesson in lessons])

    async def evaluate(self,job,policy_id,case_ids,repeats=2,max_latency_ratio=1.0,max_token_ratio=1.0):
        policy=self.store.get('execution_policies',policy_id)
        if not policy['parent_id']:raise ValueError('基础策略没有父版本，不能作为候选对照')
        base=self.store.get('execution_policies',policy['parent_id'])
        cases=[self.store.get('evolution_cases',id) for id in dict.fromkeys(case_ids)]
        env=environment(self.store);engine=engine_signature()
        executor=next((a for a in self.store.list('platform_agents') if a['id']=='planner'),{})
        record=dict(id=uid(),candidate_id=policy_id,baseline_id=base['id'],candidate_hash=policy['content_hash'],engine_hash=engine,
            environment=env,executor=executor,protocol=PROTOCOL,case_hashes={c['id']:c['content_hash'] for c in cases},repeats=repeats,
            limits={'max_latency_ratio':max_latency_ratio,'max_token_ratio':max_token_ratio},status='running',rows=[],created_at=now())
        self.store.put('policy_evaluations',record);job['evaluation_id']=record['id'];self.store.put('evolution_jobs',job)
        lab=self
        class EvaluationModel:
            def __init__(self):self.wait_seconds=0
            async def json(self,*args,**kwargs):
                if lab.wait_idle:
                    started=perf_counter();await lab.wait_idle()
                    self.wait_seconds+=perf_counter()-started
                return await lab.model.json(*args,**kwargs)
        try:
            for case in cases:
                for repeat in range(repeats):
                    order=(('baseline',base),('candidate',policy)) if repeat%2==0 else (('candidate',policy),('baseline',base))
                    for arm,selected in order:
                        if self.wait_idle:await self.wait_idle()
                        if environment(self.store)!=env or engine_signature()!=engine:raise ValueError('执行环境在评测中变化，请重新开始')
                        model=EvaluationModel()
                        result=await probe({**case,'planner':executor},selected,model)
                        result['metrics']['foreground_wait_seconds']=round(model.wait_seconds,3)
                        row=dict(case_id=case['id'],split=case['split'],repeat=repeat,arm=arm,policy_id=selected['id'],**result)
                        record['rows'].append(row);self.store.put('policy_evaluations',record)
                        job['completed_trials']=len(record['rows']);self.store.put('evolution_jobs',job)
            record['verdict']=judge_pairs(policy,cases,record['rows'],repeats,record['limits'])
            record.update(status='completed',finished_at=now())
            retain_feedback(self.store,record)
        except BaseException:
            record.update(status='interrupted',finished_at=now())
            raise
        finally:self.store.put('policy_evaluations',record)
        return record

    async def close(self):
        tasks=list(self.jobs.values())
        for task in tasks:task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
