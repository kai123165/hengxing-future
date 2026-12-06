"""Run-scoped MCP sessions owned and closed by their worker tasks."""
import asyncio
from contextvars import ContextVar
import json

current_sessions=ContextVar('current_tool_sessions',default=None)


class SessionWorker:
    def __init__(self,config,connect):
        self.config=config
        self.connect=connect
        self.queue=asyncio.Queue()
        self.pending=0
        self.task=asyncio.create_task(self.run())

    async def run(self):
        active=None
        try:
            async with self.connect(self.config) as session:
                while True:
                    selection,active=await self.queue.get()
                    result=await session.call_tool(selection['name'],arguments=selection['arguments'])
                    if not active.done():
                        active.set_result(result)
                    self.pending-=1
                    active=None
        except BaseException as error:
            if active is not None and not active.done():
                active.set_exception(error)
            while not self.queue.empty():
                _,future=self.queue.get_nowait()
                if not future.done():
                    future.set_exception(error)
            self.pending=0
            if isinstance(error,asyncio.CancelledError):
                raise

    async def call(self,selection):
        future=asyncio.get_running_loop().create_future()
        self.pending+=1
        self.queue.put_nowait((selection,future))
        return await future


class ToolSessions:
    def __init__(self):
        self.workers={}

    async def call(self,config,selection,connect):
        key=json.dumps(config,sort_keys=True,ensure_ascii=False)
        workers=self.workers.setdefault(key,[])
        workers[:]=[worker for worker in workers if not worker.task.done()]
        available=next((worker for worker in workers if worker.pending==0),None)
        if available is None and len(workers)<3:
            available=SessionWorker(config,connect)
            workers.append(available)
        worker=available or min(workers,key=lambda item:item.pending)
        return await worker.call(selection)

    async def close(self):
        tasks=[worker.task for workers in self.workers.values() for worker in workers]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
