"""Replay a saved planning candidate with recorded tool responses and no external calls."""
import argparse
import asyncio
import json
from pathlib import Path
import sqlite3
import sys
from time import perf_counter
from types import SimpleNamespace

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from backend.app.contracts import Plan,Evidence
from backend.app.places import resolve_places,ground_model_sources
from backend.app.journey_time import normalize,solve_with_fallback
from backend.app.itinerary_policy import add_meal_candidates
from backend.app.opening_hours import attach_windows
from backend.app.local_routes import enrich,travel_matrix
from backend.app.validator import validate


def key(name,args):
    args={k:v.removesuffix('市') if k in ('city','cityd') and isinstance(v,str) else v for k,v in args.items()}
    return json.dumps([name,args],sort_keys=True,ensure_ascii=False)


async def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('run_id')
    parser.add_argument('--version',type=int,default=1)
    parser.add_argument('--output',type=Path,default=ROOT/'artifacts/repair-stability/xian-meal-replay.json')
    args=parser.parse_args()
    with sqlite3.connect((ROOT/'backend/data/travel.sqlite3').as_uri()+'?mode=ro',uri=True) as db:
        run=json.loads(db.execute("SELECT data FROM records WHERE kind='runs' AND id=?",(args.run_id,)).fetchone()[0])
        record=json.loads(db.execute("SELECT data FROM records WHERE kind='plans' AND json_extract(data,'$.run_id')=? AND json_extract(data,'$.plan.version')=?",(args.run_id,args.version)).fetchone()[0])
        sources=[json.loads(row[0]) for row in db.execute("SELECT data FROM records WHERE kind='evidence' AND json_extract(data,'$.run_id')=?",(args.run_id,))]
    responses={}
    for source in sources:
        values=source['values']
        for row in values.get('responses',[]) or [values]:
            if row.get('tool') and row.get('arguments') is not None:
                responses[key(row['tool'],row['arguments'])]=row.get('result',{})
    rail_ids={j['id'] for j in record['plan'].get('rail_journeys',[])}
    for source in sources:
        rail=source['values'].get('railway')
        if rail and {j['id'] for j in rail['journeys']}!=rail_ids:
            source['values'].pop('railway')
    misses=[]
    class Gateway:
        async def call(self,configs,call,emit,domain):
            raw=responses.get(key(call['name'],call['arguments']))
            if raw is None:
                misses.append(call['name'])
                raise RuntimeError('REPLAY_TOOL_RESULT_UNAVAILABLE')
            return SimpleNamespace(structuredContent=raw.get('structuredContent'),
                content=[SimpleNamespace(**part) for part in raw.get('content',[])],model_dump=lambda **kwargs:raw)
    started=perf_counter()
    evidence=[Evidence.model_validate(e) for e in sources]
    plan=Plan.model_validate(record['plan'])
    plan.activities.extend(a for a in plan.deferred_activities if a.id not in {v.id for v in plan.activities})
    plan.deferred_activities=[]
    plan=ground_model_sources(plan,evidence,plan.model_dump(mode='json'))
    if plan.budget_preflight:
        from backend.app.budget import apply_budget
        plan=apply_budget(plan,plan.requirements,plan.budget_preflight)
    plan=add_meal_candidates(normalize(resolve_places(plan,evidence),plan.requirements),plan.requirements)
    cache={}
    gateway=Gateway()
    emit=lambda *a,**k:None
    evidence.extend(await enrich(plan,run['tool_snapshot'],gateway,emit,cache))
    arcs,additional=await travel_matrix(plan,run['tool_snapshot'],gateway,emit,cache)
    evidence.extend(additional)
    plan=solve_with_fallback(attach_windows(plan,evidence),plan.requirements,arcs,deterministic_time_limit=2)
    report=validate(plan,plan.requirements,evidence)
    from backend.app.repair_control import route_alternative
    from backend.app.loop import repair_rank
    if any(issue['code']=='SCHEDULE_LONG_WALK' for issue in report['issues']):
        evidence.extend(await enrich(plan,run['tool_snapshot'],gateway,emit,cache))
        alternative=route_alternative(plan,report,evidence)
        if alternative is not None:
            new_arcs,additional=await travel_matrix(alternative,run['tool_snapshot'],gateway,emit,cache)
            evidence.extend(additional)
            alternative=solve_with_fallback(alternative,alternative.requirements,new_arcs,deterministic_time_limit=2)
            checked=validate(alternative,alternative.requirements,evidence)
            if repair_rank(checked)<repair_rank(report):
                plan,report=alternative,checked
    result={'scope':'stored_evidence_deterministic_replay','source_run_id':args.run_id,'external_calls':0,
            'elapsed_seconds':round(perf_counter()-started,3),'solver_status':plan.computation.get('status'),
            'before_failures':[i for i in record['validation']['issues'] if i['status']=='fail'],
            'after_failures':[i for i in report['issues'] if i['status']=='fail'],
            'days':report.get('itinerary_quality',{}).get('days'),
            'scheduled_meals':[{'title':a.title,'start':a.start.isoformat(),'location':a.location}
                               for a in plan.activities if '午餐' in a.title or '晚餐' in a.title],
            'unavailable_replay_requests':len(misses)}
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(result,ensure_ascii=True))


if __name__=='__main__':
    asyncio.run(main())
