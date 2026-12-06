"""Measure exact-work reuse using a saved plan; no model or provider calls."""
import argparse
import asyncio
import json
from pathlib import Path
import sqlite3
import sys
from time import perf_counter

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from backend.app.contracts import Plan,Evidence
from backend.app.journey_time import solve_with_fallback
from backend.app.planning_solver import TravelArc,schedule_digest
from backend.app.planning_runtime import PlanningRuntime
from backend.app.planning_context import expand_context
from backend.app.supervisor import Supervisor,model_sources
from backend.app.budget import prepare_budget


class Captured(Exception):pass


async def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('run_id')
    parser.add_argument('--output',type=Path,default=ROOT/'artifacts/repair-stability/generation-runtime-benchmark.json')
    args=parser.parse_args()
    with sqlite3.connect((ROOT/'backend/data/travel.sqlite3').as_uri()+'?mode=ro',uri=True) as db:
        rows=[json.loads(r[0]) for r in db.execute("SELECT data FROM records WHERE kind='plans' AND json_extract(data,'$.run_id')=?",(args.run_id,))]
        record=max(rows,key=lambda r:r['plan']['version'])
        evidence=[json.loads(r[0]) for r in db.execute("SELECT data FROM records WHERE kind='evidence' AND json_extract(data,'$.run_id')=?",(args.run_id,))]
    plan=Plan.model_validate(record['plan']);req=plan.requirements
    arcs=[TravelArc(**row) for row in plan.computation.get('used_routes',[])]
    # Fixed deterministic search budget isolates memoization from search variation.
    options={'deterministic_time_limit':2}
    started=perf_counter()
    baseline=[await asyncio.to_thread(solve_with_fallback,plan,req,arcs,**options) for _ in range(3)]
    baseline_seconds=perf_counter()-started
    runtime=PlanningRuntime(lambda *a,**k:None)
    started=perf_counter()
    optimized=[await runtime.solve(plan,req,arcs,**options) for _ in range(3)]
    optimized_seconds=perf_counter()-started
    class Capture:
        async def json(self,instruction,data,**kwargs):
            self.data=data;self.instruction=instruction
            raise Captured()
    model=Capture()
    try:
        await Supervisor(model).plan(req,evidence,1,diagnostic={'budget_preflight':prepare_budget(req,[Evidence.model_validate(e) for e in evidence])})
    except Captured:pass
    restored=expand_context(model.data)
    writer=Capture()
    try:await Supervisor(writer).write_roadbook(plan,evidence,record['validation'])
    except Captured:pass
    unscoped=expand_context(writer.data)
    unscoped['evidence']=model_sources(evidence)
    result={'scope':'same_saved_input_compute_and_context_only','source_run_id':args.run_id,'external_calls':0,
        'baseline':{'solve_calls':3,'seconds':round(baseline_seconds,3),'signatures':[schedule_digest(p) for p in baseline]},
        'optimized':{'seconds':round(optimized_seconds,3),'performance':runtime.snapshot(),'signatures':[schedule_digest(p) for p in optimized]},
        'results_equal':all(schedule_digest(p)==schedule_digest(baseline[0]) for p in [*baseline,*optimized]),
        'context':{'expanded_characters':len(json.dumps(restored,ensure_ascii=False)),
                   'factored_characters':len(json.dumps(model.data,ensure_ascii=False)),
                   'fact_count':len(model.data.get('context_facts',{})),
                   'source_records':len(evidence),'instruction_characters':len(model.instruction)}}
    result['writer_context']={'all_evidence_characters':len(json.dumps(unscoped,ensure_ascii=False)),
        'scoped_and_factored_characters':len(json.dumps(writer.data,ensure_ascii=False)),
        'policy':'chosen_transport_and_all_food_stay_weather_candidates','complete_evidence_records_in_storage':len(evidence)}
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(result,ensure_ascii=True))


if __name__=='__main__':asyncio.run(main())
