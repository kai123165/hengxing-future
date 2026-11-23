"""Shared capacity, priority queue and load-aware selection across runs."""
import asyncio
from contextlib import asynccontextmanager
from .errors import ExecutionError

class AgentPool:
    def __init__(self):
        self.condition=asyncio.Condition();self.active={};self.total=0;self.queue=[];self.serial=0

    @asynccontextmanager
    async def reserve(self,task,configs,failed,emit,gate=None):
        snap=task.platform_snapshot;settings=snap['settings'];candidates=[]
        for agent in snap['agents']:
            if agent['role']!='specialist' or not agent['enabled'] or task.capability not in agent['capabilities']:continue
            tools=[c for c in configs if c['enabled'] and c['status']=='connected' and task.capability in c['capabilities'] and c['allowed_tools'] and (not agent['tool_ids'] or c['id'] in agent['tool_ids'])]
            from .adapters import tool_catalog
            tools=[c for c in tools if tool_catalog(task.capability,[c])]
            if tools:candidates.append((agent,tools))
        if not candidates:raise ExecutionError('AGENT_UNAVAILABLE',task.capability,task.task_id)
        alternatives=[x for x in candidates if x[0]['id'] not in failed]
        if alternatives:candidates=alternatives
        self.serial+=1;ticket={'sequence':self.serial,'priority':task.priority,'task_id':task.task_id,'candidates':candidates,'limit':settings['global_concurrency'],'gate':gate}
        selected=None
        def available(t):return [(a,tools) for a,tools in t['candidates'] if self.active.get(a['id'],0)<a['capacity']]
        async with self.condition:
            self.queue.append(ticket)
            emit('task.queued','scheduler','waiting','任务进入共享队列，等待全局容量与合适执行者',task_id=task.task_id)
            try:
                while True:
                    eligible=sorted([t for t in self.queue if available(t) and self.total<t['limit'] and (t['gate'] is None or t['gate'].is_set())],key=lambda t:(-t['priority'],t['sequence']))
                    if eligible and eligible[0] is ticket:
                        selected=min(available(ticket),key=lambda x:(self.active.get(x[0]['id'],0)/x[0]['capacity'],-x[0]['priority'],x[0]['id']))
                        a=selected[0];self.active[a['id']]=self.active.get(a['id'],0)+1;self.total+=1
                        self.queue.remove(ticket);break
                    await self.condition.wait()
            except BaseException:
                if ticket in self.queue:self.queue.remove(ticket)
                self.condition.notify_all();raise
        try:yield selected
        finally:
            async with self.condition:
                id=selected[0]['id'];self.active[id]-=1;self.total-=1;self.condition.notify_all()

    def status(self):return {'active':self.total,'per_agent':dict(self.active),'waiting':len(self.queue),'queued_tasks':[{'task_id':t['task_id'],'priority':t['priority']} for t in self.queue]}

    async def wake(self):
        async with self.condition:self.condition.notify_all()
