"""Reuse work only within one run and its frozen service configuration."""
import asyncio
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import asdict
import hashlib
import json
from time import perf_counter

current_runtime=ContextVar('planning_runtime',default=None)
PLAN_PROSE=('summary','transport','lodging_food','weather_strategy','checklist','daily_guides','weather_options',
            'stay_guide','dining_guide','budget_advice','booking_timeline','packing_list','trip_tips','transport_legs')
ACTIVITY_PROSE=('reason','alternative','practical_tips','weather_precautions')


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,default=str).encode()).hexdigest()


async def ordered_parallel(items,operation,limit=3):
    slots=asyncio.Semaphore(limit)
    async def run(item):
        async with slots:return await operation(item)
    async with asyncio.TaskGroup() as group:
        tasks=[group.create_task(run(item)) for item in items]
    return [task.result() for task in tasks]


class PlanningRuntime:
    def __init__(self,emit):
        self.emit=emit
        self.tool_results={};self.tool_locks={};self.solutions={};self.route_stages={}
        self.counts={'tool_reuses':0,'solve_reuses':0,'route_reuses':0,'solve_calls':0,'solve_seconds':0.0}

    async def tool(self,config,call,operation,domain):
        reusable=call['name'].startswith(('maps_direction_','maps_geo','maps_text_search','maps_around_search','maps_search_detail'))
        if not reusable:return await operation()
        key=digest([config,call])
        async with self.tool_locks.setdefault(key,asyncio.Lock()):
            if key in self.tool_results:
                self.counts['tool_reuses']+=1
                self.emit('tool.reused',domain,'success','复用本轮同参数的已核验工具响应',tool=call['name'])
                return deepcopy(self.tool_results[key])
            result=await operation()
            self.tool_results[key]=deepcopy(result)
            return result

    async def solve(self,plan,req,routes=(),**options):
        from .journey_time import solve_with_fallback
        payload=plan.model_dump(mode='json')
        for field in ('computation','version',*PLAN_PROSE):payload.pop(field,None)
        for activity in [*payload['activities'],*payload.get('candidate_activities',[])]:
            for field in ACTIVITY_PROSE:activity.pop(field,None)
        key=digest([payload,req.model_dump(mode='json'),[asdict(a) for a in routes],options])
        if key in self.solutions:
            self.counts['solve_reuses']+=1
            self.emit('schedule.reused','planner','success','输入、路线和约束相同，复用已完成的求解')
            source,cached=self.solutions[key]
            result=cached.model_copy(deep=True);result.version=plan.version
            for field in PLAN_PROSE:
                if getattr(plan,field)!=getattr(source,field):setattr(result,field,deepcopy(getattr(plan,field)))
            notes={a.id:a for a in [*result.activities,*plan.activities]}
            original_notes={a.id:a for a in [*result.activities,*source.activities]}
            for activity in result.activities:
                for field in ACTIVITY_PROSE:
                    old=getattr(original_notes[activity.id],field);new=getattr(notes[activity.id],field)
                    if new!=old:
                        if field=='practical_tips':
                            additions=[tip for tip in activity.practical_tips if tip not in old]
                            new=list(dict.fromkeys([*new,*additions]))
                        setattr(activity,field,deepcopy(new))
            return result
        started=perf_counter()
        result=await asyncio.to_thread(solve_with_fallback,plan,req,routes,**options)
        elapsed=perf_counter()-started
        self.counts['solve_calls']+=1;self.counts['solve_seconds']+=elapsed
        if result.computation.get('status') in ('OPTIMAL','FEASIBLE'):
            self.solutions[key]=(plan.model_copy(deep=True),result.model_copy(deep=True))
        self.emit('schedule.measured','planner','success','已记录本次求解耗时',elapsed_seconds=round(elapsed,3),solver_status=result.computation.get('status'))
        return result

    def route_key(self,plan):
        data=plan.model_dump(mode='json')
        for activity in data['activities']:
            for field in ACTIVITY_PROSE:activity.pop(field,None)
        fields=('requirements','rail_journeys','driving_journeys','activities','time_skeleton','costs','budget_preflight')
        return digest({k:data[k] for k in fields})

    def reuse_routes(self,plan):
        key=self.route_key(plan)
        if key not in self.route_stages:return None
        activities,unknowns,routes=self.route_stages[key]
        updates={a.id:a for a in activities}
        fields=('location','city','travel_mode','origin_location','destination_location','transfer_minutes','buffer_minutes',
                'includes_transfer','transfer_reliability','transfer_before_start','transfer_predecessor_id','transportation','evidence_ids')
        for activity in plan.activities:
            for field in fields:setattr(activity,field,deepcopy(getattr(updates[activity.id],field)))
        plan.unknowns=list(dict.fromkeys([*plan.unknowns,*unknowns]))
        self.counts['route_reuses']+=1
        self.emit('routes.reused','planner','success','地点、时段和交通条件未变，复用逐段路线与候选矩阵')
        return deepcopy(routes)

    def remember_routes(self,key,plan,routes):
        self.route_stages[key]=(deepcopy(plan.activities),list(plan.unknowns),deepcopy(routes))

    def snapshot(self):
        return {**self.counts,'solve_seconds':round(self.counts['solve_seconds'],3),'scope':'same_run_exact_inputs'}
