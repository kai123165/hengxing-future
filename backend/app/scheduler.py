import asyncio
import httpx
from contextlib import asynccontextmanager
from time import perf_counter
from typing import TypedDict
from langgraph.graph import StateGraph, START, END
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from .contracts import CAPABILITIES, Task, ServiceQuery, Evidence
from .store import uid, now
from .errors import describe, ExecutionError

TASK_TIMEOUT_SECONDS=210

class ExecutionState(TypedDict):
    assignment: dict
    result: dict

class Engine:
    def __init__(self, gateway, checkpoint_path):
        self.gateway=gateway
        self.checkpoint_path=checkpoint_path
        self.saver=None
    async def start(self):
        self.context=AsyncSqliteSaver.from_conn_string(self.checkpoint_path)
        self.saver=await self.context.__aenter__()
        await self.saver.setup()
    async def close(self):
        if self.saver is not None:
            await self.context.__aexit__(None,None,None)
            self.saver=None
    async def execute(self, assignment, req, emit, run_id):
        async def specialist(state):
            emit('task.started',assignment['capability'],'running','LangGraph 专项子图开始',task_id=assignment['task_id'],attempt=assignment['attempt'])
            result=await self.gateway.execute(assignment,req,emit)
            return {'result':result.model_dump(mode='json')}
        graph=StateGraph(ExecutionState)
        graph.add_node('specialist',specialist)
        graph.add_edge(START,'specialist'); graph.add_edge('specialist',END)
        compiled=graph.compile(checkpointer=self.saver)
        state=await compiled.ainvoke({'assignment':assignment},{'configurable':{'thread_id':f'{run_id}:{assignment["task_id"]}:{assignment["attempt"]}'}})
        return state['result']

class Registry:
    def __init__(self,store=None):self.store=store;self.reset()
    def reset(self):
        from .agent_pool import AgentPool
        self.slots={d:asyncio.Semaphore(1) for d in (*CAPABILITIES,'rental')};self.pool=AgentPool(self.store)
    @asynccontextmanager
    async def reserve(self,task,configs,failed,emit,gate=None,scheduling=None):
        if task.capability=='knowledge':
            # Built-in offline service: no platform agent or MCP tool is required.
            async with self.slots['knowledge']:
                agent={'id':'knowledge','name':'本地知识服务','version':1,'role':'service','capabilities':['knowledge'],'enabled':True,'capacity':1,'priority':0}
                emit('scheduler.task_decision','scheduler','success','本地知识任务使用内置离线检索',task_id=task.task_id,executor_agent_id=agent['id'],agent_version=agent.get('version'))
                yield (agent,[])
            return
        if task.platform_snapshot:
            async with self.pool.reserve(task,configs,failed,emit,gate,scheduling) as result:yield result
        else:
            async with self.slots[task.capability]:yield ({'id':task.capability,'name':task.capability,'version':1},self.match(task,configs))

    def record_result(self,agent,capability,success,latency_seconds,failure_code=None,settings=None):
        self.pool.record(agent,capability,success,latency_seconds,failure_code,settings)

    def estimate_duration(self,task):
        if task.estimated_duration_seconds is not None:return task.estimated_duration_seconds,'task_override'
        observed=self.pool.capability_latency(task.capability)
        if observed is not None:return observed,'recent_agent_latency'
        return {'traffic':8,'hotel':6,'weather':3,'spots':6,'food':5,'knowledge':1}.get(task.capability,5),'capability_default'

    def memory(self,agent,run_id):
        if not self.store or agent.get('memory_scope')!='agent_session':return []
        try:
            run=self.store.get('runs',run_id);return self.store.get('agent_memory',run['session_id']+':'+agent['id']+':'+str(agent['version']))['items'][-agent['memory_turns']:]
        except KeyError:return []

    def remember(self,agent,run_id,result):
        if not self.store or agent.get('memory_scope')!='agent_session':return
        run=self.store.get('runs',run_id);key=run['session_id']+':'+agent['id']+':'+str(agent['version'])
        if run.get('agent_memory_epoch')!=self.store.get('sessions',run['session_id']).get('agent_memory_epoch'):return
        items=self.memory(agent,run_id)
        import json
        items.append({'evidence_id':result.get('id'),'provider':result.get('provider'),'source_type':result.get('source_type'),'observations':json.dumps(result.get('values',{}),ensure_ascii=False)[:4000],'queried_at':result.get('queried_at')})
        self.store.put('agent_memory',{'id':key,'session_id':run['session_id'],'agent_id':agent['id'],'items':items[-agent['memory_turns']:]})
    def match(self, task, configs):
        from .adapters import tool_catalog, tool_capability
        tools=[c for c in configs if c['enabled'] and c['status']=='connected' and tool_capability(task.capability) in c['capabilities'] and c['allowed_tools']]
        tools=[c for c in tools if tool_catalog(task.capability,[c])]
        if not tools: raise ValueError('CAPABILITY_UNAVAILABLE：'+task.capability)
        return tools

class Scheduler:
    def __init__(self, engine, registry, concurrency=3):
        self.engine=engine; self.registry=registry; self.concurrency=concurrency
    @staticmethod
    def validate(tasks):
        ids={t.task_id for t in tasks}
        if len(ids)!=len(tasks): raise ValueError('DUPLICATE_TASK')
        done=set()
        while len(done)<len(tasks):
            ready=[t for t in tasks if t.task_id not in done and set(t.dependencies)<=done]
            if not ready: raise ValueError('DAG_CYCLE_OR_MISSING_DEPENDENCY')
            done.update(t.task_id for t in ready)
    def analyze(self,tasks):
        children={t.task_id:[] for t in tasks};indegree={t.task_id:len(t.dependencies) for t in tasks}
        duration={};duration_source={}
        for task in tasks:
            duration[task.task_id],duration_source[task.task_id]=self.registry.estimate_duration(task)
            for dependency in task.dependencies:children[dependency].append(task.task_id)
        ready=sorted(t.task_id for t in tasks if indegree[t.task_id]==0);order=[]
        while ready:
            task_id=ready.pop(0);order.append(task_id)
            for child in children[task_id]:
                indegree[child]-=1
                if indegree[child]==0:ready.append(child);ready.sort()
        downstream={};critical={};critical_seconds={}
        for task_id in reversed(order):
            descendants=set()
            for child in children[task_id]:descendants.add(child);descendants.update(downstream[child])
            downstream[task_id]=descendants;critical[task_id]=1+max((critical[child] for child in children[task_id]),default=0)
            critical_seconds[task_id]=round(duration[task_id]+max((critical_seconds[child] for child in children[task_id]),default=0),4)
        return {t.task_id:dict(critical_path_length=critical[t.task_id],critical_path_seconds=critical_seconds[t.task_id],estimated_duration_seconds=duration[t.task_id],duration_source=duration_source[t.task_id],downstream_count=len(downstream[t.task_id]),urgency=round(t.priority*10+critical_seconds[t.task_id]*2+len(downstream[t.task_id])*2,4)) for t in tasks}
    async def run(self, tasks, req, configs, emit, run_id, gate, cancelled, save):
        self.validate(tasks)
        if not tasks:return []
        settings=(tasks[0].platform_snapshot or {}).get('settings',{})
        mode=settings.get('scheduling_mode','dynamic') if tasks[0].platform_snapshot else 'static'
        metrics=self.analyze(tasks) if mode=='dynamic' else {}
        if mode=='dynamic':
            emit('scheduler.dag_analyzed','scheduler','success','已计算任务关键路径与下游影响',payload={'mode':mode,'tasks':[dict(task_id=task_id,**values) for task_id,values in metrics.items()]})
        done={}; pending={t.task_id:t for t in tasks}; active={};decisions={}
        condition_sources={g['source_task_id'] for t in tasks for g in t.guards}
        for t in tasks:
            if t.requirement_version!=req.version: raise ValueError('STALE_REQUIREMENT_VERSION')
            if not isinstance(req,ServiceQuery) and not t.guards and t.task_id not in condition_sources and t.capability=='traffic':self.registry.match(t,configs)
        async def execute(t):
            failed=[]
            attempts=(t.platform_snapshot or {}).get('settings',{}).get('max_attempts',2)
            for attempt in range(1,attempts+1):
                retry_delay=False
                await gate.wait()
                if cancelled(): raise asyncio.CancelledError()
                scheduling=dict(mode=mode,run_id=run_id,priority=t.priority,**metrics.get(t.task_id,{}))
                async with self.registry.reserve(t,configs,failed,emit,gate,scheduling) as (agent,tools):
                    if failed and agent['id'] not in failed:emit('agent.switched',t.capability,'running','前一执行者失败，切换到 '+agent['name'],task_id=t.task_id,executor_agent_id=agent['id'],agent_version=agent['version'])
                    assignment=dict(**t.model_dump(exclude={'platform_snapshot'}),dependency_results={d:done[d] for d in t.dependencies if done[d] is not None},attempt=attempt,tools=tools,executor=agent['id'],agent_config=agent,agent_memory=self.registry.memory(agent,run_id),scheduling=scheduling,timeout=TASK_TIMEOUT_SECONDS)
                    save('task_attempts',dict(id=f'{run_id}:{t.task_id}:{attempt}',assignment=assignment,status='assigned'))
                    emit('task.assigned',t.capability,'running','分派给 '+agent['name'],task_id=t.task_id,attempt=attempt,executor_agent_id=agent['id'],agent_version=agent['version'])
                    started=perf_counter()
                    try:
                        result=await asyncio.wait_for(self.engine.execute(assignment,req,emit,run_id),TASK_TIMEOUT_SECONDS)
                        self.registry.record_result(agent,t.capability,True,perf_counter()-started,settings=settings)
                        result['execution']={'agent_id':agent['id'],'agent_version':agent['version'],'task_id':t.task_id,'attempt':attempt}
                        if cancelled(): raise asyncio.CancelledError()
                        save('task_attempts',dict(id=f'{run_id}:{t.task_id}:{attempt}',assignment=assignment,status='succeeded',result=result))
                        self.registry.remember(agent,run_id,result)
                        emit('task.succeeded',t.capability,'success','专项查询完成，存在部分缺失数据' if result.get('values',{}).get('errors') else '专项查询完成，证据已保存',task_id=t.task_id,attempt=attempt)
                        return result
                    except (TimeoutError,ConnectionError,httpx.TimeoutException,httpx.NetworkError,httpx.RemoteProtocolError) as exc:
                        info=describe(exc);self.registry.record_result(agent,t.capability,False,perf_counter()-started,info['code'],settings)
                        save('task_attempts',dict(id=f'{run_id}:{t.task_id}:{attempt}',assignment=assignment,status='failed',error=type(exc).__name__,failure={**info,'node':t.capability,'task_id':t.task_id}))
                        emit('task.failed',t.capability,'failed','工具调用超时或连接中断',task_id=t.task_id,attempt=attempt)
                        failed.append(agent['id'])
                        if attempt==attempts: raise
                        emit('task.retry_scheduled','scheduler','running','安排技术重试，不消耗方案修复次数',task_id=t.task_id,attempt=attempt+1)
                    except asyncio.CancelledError:
                        save('task_attempts',dict(id=f'{run_id}:{t.task_id}:{attempt}',assignment=assignment,status='cancelled'))
                        raise
                    except Exception as exc:
                        info=describe(exc);self.registry.record_result(agent,t.capability,False,perf_counter()-started,info['code'],settings)
                        save('task_attempts',dict(id=f'{run_id}:{t.task_id}:{attempt}',assignment=assignment,status='failed',error=type(exc).__name__,failure={**info,'node':t.capability,'task_id':t.task_id}))
                        emit('task.failed',t.capability,'failed',info['message'],task_id=t.task_id,attempt=attempt,error_code=info['code'])
                        failed.append(agent['id'])
                        if attempt<attempts and info['code'] in {'TOOL_RATE_LIMIT','TOOL_CONNECTION_FAILED','EXECUTION_TIMEOUT','MODEL_TIMEOUT','MODEL_INVALID_JSON','TOOL_PLAN_INVALID','PLAN_FORMAT_INVALID'}:
                            emit('task.retry_scheduled','scheduler','running','任务暂时失败，将按配置重试',task_id=t.task_id,attempt=attempt+1,error_code=info['code'])
                            retry_delay=True
                        else:raise ExecutionError(info['code'],info.get('node') or t.capability,info.get('task_id') or t.task_id,info.get('tool')) from None
                # A retry or pause must not retain the failed attempt's capacity.
                if retry_delay:await asyncio.sleep(1)
        try:
            while pending or active:
                await gate.wait()
                if cancelled(): raise asyncio.CancelledError()
                ready=sorted([t for t in pending.values() if set(t.dependencies)<=done.keys()],key=lambda t:(-(metrics.get(t.task_id,{}).get('urgency',t.priority*10) if mode=='dynamic' else t.priority),t.task_id))
                selected=[]
                for t in ready:
                    take=True
                    for guard in t.guards:
                        key=guard['condition_id']
                        if key not in decisions:
                            from .branching import evaluate
                            decision=evaluate(guard,done.get(guard['source_task_id']),req);decisions[key]=decision
                            emit('workflow.branch_decided','scheduler','success','执行结果条件选择：'+{'true':'满足','false':'不满足','unknown':'结果未知'}[decision['branch']],condition_id=key,source_task_id=guard['source_task_id'],result_path=guard['path'],operator=guard['operator'],expected=guard.get('expected'),**decision)
                            save('branch_decisions',dict(id=run_id+':'+key,run_id=run_id,condition_id=key,source_task_id=guard['source_task_id'],result_path=guard['path'],operator=guard['operator'],expected=guard.get('expected'),**decision))
                        if decisions[key]['branch']!=guard['branch']:take=False;break
                    if take:selected.append(t)
                    else:
                        del pending[t.task_id];done[t.task_id]=None
                        save('tasks',dict(id=run_id+':'+t.task_id,run_id=run_id,status='skipped',**t.model_dump(exclude={'platform_snapshot'})))
                        emit('task.skipped',t.capability,'skipped','未选中的条件分支，不调用工具',task_id=t.task_id)
                ready=selected
                run_limit=(tasks[0].platform_snapshot or {}).get('settings',{}).get('run_concurrency',self.concurrency)
                for t in ready[:max(0,run_limit-len(active))]:
                    del pending[t.task_id]
                    emit('task.ready',t.capability,'waiting','任务输入和依赖已就绪',task_id=t.task_id)
                    active[asyncio.create_task(execute(t))]=t.task_id
                if not active:
                    if ready or pending:raise RuntimeError('DAG_BLOCKED')
                    break
                finished,_=await asyncio.wait(active,return_when=asyncio.FIRST_COMPLETED)
                for future in finished:
                    task_id=active.pop(future)
                    try: done[task_id]=future.result()
                    except Exception as exc:
                        task=next(t for t in tasks if t.task_id==task_id)
                        if not isinstance(req,ServiceQuery) and task_id not in condition_sources and task.capability=='traffic':raise
                        failure={**describe(exc),'node':task.capability,'task_id':task_id}
                        emit('task.failed',task.capability,'failed',failure['message'],task_id=task_id,error_code=failure['code'])
                        done[task_id]=Evidence(id=uid(),source_type='unknown',provider=task.capability,queried_at=now(),
                            values={'capability':task.capability,'question':task.inputs.get('question'),'failure':failure},missing=[failure['message']]).model_dump(mode='json')
            return [done[t.task_id] for t in tasks if t.publish_result and done[t.task_id] is not None]
        finally:
            for future in active: future.cancel()
            if active: await asyncio.gather(*active,return_exceptions=True)
