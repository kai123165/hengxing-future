"""Shared capacity, fair priority queue and capability-aware selection across runs."""
import asyncio
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from .errors import ExecutionError


class AgentPool:
    def __init__(self, store=None, clock=None):
        self.condition=asyncio.Condition();self.active={};self.total=0;self.queue=[];self.serial=0
        self.store=store;self.clock=clock or time.monotonic
        self.history=defaultdict(lambda:deque(maxlen=20));self.cooldown_until={}
        self.last_run=None;self.run_streak=0;self.turn_serial=0;self.run_last_turn={}
        if self.store:
            for record in self.store.list('agent_performance'):
                key=(record['agent_id'],record['agent_version'],record['capability'])
                if record.get('items'):self.history[key]=deque(record['items'][-20:],maxlen=20)

    @staticmethod
    def _key(agent,capability):return (agent['id'],agent.get('version',1),capability)
    @staticmethod
    def _record_id(key):return f'{key[0]}:{key[1]}:{key[2]}'

    def record(self,agent,capability,success,latency_seconds,failure_code=None,settings=None):
        settings=settings or {};key=self._key(agent,capability)
        self.history[key].append(dict(success=bool(success),latency_seconds=max(0,float(latency_seconds)),failure_code=failure_code,recorded_at=self.clock()))
        consecutive=0
        for item in reversed(self.history[key]):
            if item['success']:break
            consecutive+=1
        if success:self.cooldown_until.pop(key,None)
        elif consecutive>=settings.get('failure_threshold',3):
            cooldown = settings.get('failure_cooldown_seconds',30)
            if cooldown>0:
                self.cooldown_until[key]=self.clock()+cooldown
        if self.store:
            self.store.put('agent_performance',dict(id=self._record_id(key),agent_id=key[0],agent_version=key[1],capability=key[2],items=list(self.history[key])))

    def profile(self,agent,capability):
        key=self._key(agent,capability);items=list(self.history.get(key,()))
        cooldown=max(0,self.cooldown_until.get(key,0)-self.clock())
        if not items:return dict(sample_count=0,success_rate=None,error_rate=None,avg_latency_seconds=None,consecutive_failures=0,cooldown_active=cooldown>0,cooldown_remaining_seconds=round(cooldown,2))
        count=len(items);successes=sum(item['success'] for item in items);consecutive=0
        for item in reversed(items):
            if item['success']:break
            consecutive+=1
        return dict(sample_count=count,success_rate=round(successes/count,4),error_rate=round((count-successes)/count,4),avg_latency_seconds=round(sum(item['latency_seconds'] for item in items)/count,4),consecutive_failures=consecutive,cooldown_active=cooldown>0,cooldown_remaining_seconds=round(cooldown,2))

    def capability_latency(self,capability):
        values=[item['latency_seconds'] for (_,_,domain),items in self.history.items() if domain==capability for item in items if item['success']]
        return round(sum(values)/len(values),4) if values else None

    def _score(self,agent,capability,tools):
        load=self.active.get(agent['id'],0)/agent['capacity'];profile=self.profile(agent,capability)
        if profile['sample_count']:performance=-profile['success_rate']*30+profile['error_rate']*20+min(15,profile['avg_latency_seconds']/10)
        else:performance=5
        if profile['cooldown_active']:performance+=100
        score=load*30-agent['priority']*0.5+performance
        return round(score,4),dict(agent_id=agent['id'],agent_version=agent.get('version'),score=round(score,4),load_ratio=round(load,4),configured_priority=agent['priority'],profile=profile,tool_ids=[tool['id'] for tool in tools])

    @asynccontextmanager
    async def reserve(self,task,configs,failed,emit,gate=None,scheduling=None):
        snap=task.platform_snapshot;settings=snap['settings'];scheduling=scheduling or {};mode=scheduling.get('mode','static')
        candidates=[]
        from .adapters import tool_catalog, tool_capability
        for agent in snap['agents']:
            if agent['role']!='specialist' or not agent['enabled'] or task.capability not in agent['capabilities']:continue
            tools=[c for c in configs if c['enabled'] and c['status']=='connected' and tool_capability(task.capability) in c['capabilities'] and c['allowed_tools'] and (not agent['tool_ids'] or c['id'] in agent['tool_ids'])]
            tools=[c for c in tools if tool_catalog(task.capability,[c])]
            if tools:candidates.append((agent,tools))
        if not candidates:raise ExecutionError('AGENT_UNAVAILABLE',task.capability,task.task_id)
        alternatives=[x for x in candidates if x[0]['id'] not in failed]
        if alternatives:candidates=alternatives
        cooldown_bypassed=False
        if mode=='dynamic':
            healthy=[x for x in candidates if not self.profile(x[0],task.capability)['cooldown_active']]
            if healthy:candidates=healthy
            elif candidates:cooldown_bypassed=True
        urgency=scheduling.get('urgency',task.priority*10);run_id=scheduling.get('run_id')
        self.serial+=1;ticket={'sequence':self.serial,'priority':task.priority,'task_id':task.task_id,'candidates':candidates,'limit':settings['global_concurrency'],'gate':gate,'mode':mode,'urgency':urgency,'scheduling':scheduling,'enqueued_at':self.clock(),'run_id':run_id,'aging_cap':settings.get('aging_cap',50),'fairness_limit':settings.get('max_consecutive_tasks_per_run',4)}
        selected=None;decision=None
        def available(t):return [(a,tools) for a,tools in t['candidates'] if self.active.get(a['id'],0)<a['capacity']]
        def effective(t, now):
            if t['mode']=='static':return t['priority']
            waited=max(0,now-t['enqueued_at']);value=t['urgency']+min(t['aging_cap'],waited*2)
            if t['run_id'] is not None and t['run_id']==self.last_run and self.run_streak>=t['fairness_limit']:value-=1000
            return value
        def head(ordered, now):
            limits=[t['fairness_limit'] for t in ordered if t['mode']=='dynamic']
            if limits and ordered[0]['mode']=='dynamic' and self.last_run is not None and self.run_streak>=min(limits):
                others=[t for t in ordered if t['mode']=='dynamic' and t['run_id']!=self.last_run]
                if others:return min(others,key=lambda t:(self.run_last_turn.get(t['run_id'],-1),-effective(t,now),t['sequence']))
            return ordered[0]
        async with self.condition:
            self.queue.append(ticket)
            emit('task.queued','scheduler','waiting','任务进入共享队列，等待全局容量与合适执行者',task_id=task.task_id)
            try:
                while True:
                    eligible=[t for t in self.queue if available(t) and self.total<t['limit'] and (t['gate'] is None or t['gate'].is_set())]
                    now = self.clock()
                    ordered=sorted(eligible,key=lambda t:(-effective(t,now),t['sequence']))
                    selected_head=head(ordered,now) if eligible else None
                    fairness_applied=bool(eligible and selected_head is not ordered[0])
                    if eligible and selected_head is ticket:
                        waited = max(0,now-ticket['enqueued_at'])
                        fairness_penalty=round(effective(ticket,now)-(ticket['urgency']+min(ticket['aging_cap'],waited*2)),4) if mode=='dynamic' else 0
                        fairness_yielded_by=ordered[0]['run_id'] if mode=='dynamic' and fairness_applied else None
                        if mode=='dynamic':
                            scored=[]
                            for a,tools in available(ticket):
                                score,detail=self._score(a,task.capability,tools);scored.append((score,detail['agent_id'],a,tools,detail))
                            chosen=min(scored,key=lambda item:(item[0],item[1]));selected=(chosen[2],chosen[3])
                            decision=dict(mode=mode,selected_agent_id=selected[0]['id'],effective_priority=round(effective(ticket,now),4),wait_seconds=round(waited,4),candidate_scores=[item[4] for item in scored],run_id=run_id,run_streak_before=self.run_streak,run_streak=self.run_streak,fairness_penalty=fairness_penalty,fairness_yielded_by=fairness_yielded_by,cooldown_bypassed=cooldown_bypassed,reason='动态评分：DAG紧迫度、等待老化、跨运行公平、近期表现与当前负载')
                        else:
                            selected=min(available(ticket),key=lambda x:(self.active.get(x[0]['id'],0)/x[0]['capacity'],-x[0]['priority'],x[0]['id']))
                            decision=dict(mode=mode,selected_agent_id=selected[0]['id'],effective_priority=effective(ticket,now),wait_seconds=round(waited,4),run_id=run_id,run_streak_before=self.run_streak,run_streak=self.run_streak,fairness_penalty=0,fairness_yielded_by=None,cooldown_bypassed=False,reason='静态调度：任务优先级、FIFO、当前负载与配置优先级')
                        if mode=='dynamic' and fairness_applied:decision['fairness_policy']='least_recently_served_run'
                        a=selected[0];self.active[a['id']]=self.active.get(a['id'],0)+1;self.total+=1
                        if run_id is not None:
                            self.turn_serial+=1
                            self.run_streak=self.run_streak+1 if self.last_run==run_id else 1;self.last_run=run_id
                            self.run_last_turn[run_id]=self.turn_serial
                            if len(self.run_last_turn)>1024:
                                active_runs={t['run_id'] for t in self.queue if t['run_id'] is not None};active_runs.add(run_id)
                                self.run_last_turn={key:value for key,value in self.run_last_turn.items() if key in active_runs}
                        decision['run_streak']=self.run_streak
                        self.queue.remove(ticket);break
                    await self.condition.wait()
            except BaseException:
                if ticket in self.queue:self.queue.remove(ticket)
                self.condition.notify_all();raise
        try:
            emit('scheduler.task_decision','scheduler','success','已选择任务执行者',task_id=task.task_id,executor_agent_id=selected[0]['id'],agent_version=selected[0].get('version'),scheduling={**scheduling,**decision})
            yield (selected[0],selected[1])
        finally:
            async with self.condition:
                id=selected[0]['id'];self.active[id]-=1;self.total-=1;self.condition.notify_all()

    def status(self):
        profiles=[]
        for (agent_id,version,capability),items in sorted(self.history.items()):
            if not items:continue
            agent={'id':agent_id,'version':version}
            profiles.append(dict(agent_id=agent_id,agent_version=version,capability=capability,**self.profile(agent,capability)))
        cooldowns=[dict(agent_id=key[0],agent_version=key[1],capability=key[2],remaining_seconds=round(max(0,value-self.clock()),2)) for key,value in sorted(self.cooldown_until.items()) if value>self.clock()]
        return {'active':self.total,'per_agent':dict(self.active),'waiting':len(self.queue),'queued_tasks':[{'task_id':t['task_id'],'priority':t['priority'],'run_id':t['run_id']} for t in self.queue],'profiles':profiles,'cooldowns':cooldowns,'capability_latency_seconds':{domain:self.capability_latency(domain) for domain in ('traffic','hotel','weather','spots','food','knowledge')}}

    async def wake(self):
        async with self.condition:self.condition.notify_all()
