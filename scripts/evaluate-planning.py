"""Replay saved source snapshots locally. Never calls models or external tools."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sqlite3
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))

from backend.app.contracts import Evidence, Plan
from backend.app.opening_hours import attach_windows
from backend.app.planning_solver import solve_itinerary
from backend.app.validator import validate


def failures(report):
    return Counter(i['code'] for i in report['issues'] if i['status']=='fail')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database',type=Path,default=ROOT/'backend/data/travel.sqlite3')
    parser.add_argument('--limit',type=int,default=20)
    parser.add_argument('--output',type=Path,default=ROOT/'output/planning-evaluation.json')
    args=parser.parse_args()
    rows=[];seen=set()
    with sqlite3.connect(args.database.resolve().as_uri()+'?mode=ro',uri=True) as db:
        records=db.execute("SELECT data FROM records WHERE kind='plans' ORDER BY rowid DESC").fetchall()
        for (raw,) in records:
            record=json.loads(raw)
            if record['run_id'] in seen or record['plan'].get('computation'):
                continue
            seen.add(record['run_id'])
            plan=Plan.model_validate(record['plan']);req=plan.requirements
            evidence=[Evidence.model_validate(json.loads(r[0])) for r in db.execute(
                "SELECT data FROM records WHERE kind='evidence' AND json_extract(data,'$.run_id')=?",(record['run_id'],))]
            before=validate(plan,req,evidence)
            after_plan=solve_itinerary(attach_windows(plan,evidence),req)
            after=validate(after_plan,req,evidence)
            rows.append(dict(source_plan_id=record['id'],before_failures=dict(failures(before)),
                after_failures=dict(failures(after)),solver_status=after_plan.computation['status'],
                known_total_before_cents=before['total_cents'],known_total_after_cents=after['total_cents'],
                benefits=after_plan.computation.get('benefits'),
                input_kind='synthetic_fixture' if plan.costs and all(c.reliability=='simulated' for c in plan.costs) else 'saved_resource_snapshot',
                estimated_legs=sum(a.transfer_reliability!='real' for a in plan.activities)))
            if len(rows)>=args.limit:
                break
    result=dict(scope='offline_replay_of_saved_candidates_and_source_snapshots',external_calls=0,
                source_database_modified=False,resource_candidates_refreshed=False,
                cases=len(rows),passed_before=sum(not r['before_failures'] for r in rows),
                passed_after=sum(not r['after_failures'] for r in rows),
                unresolved_route_data_cases=sum('SCHEDULE_DATA_MISSING' in r['after_failures'] for r in rows),
                input_kinds=dict(Counter(r['input_kind'] for r in rows)),
                resolved_failure_count=sum(sum(r['before_failures'].values()) for r in rows)-sum(sum(r['after_failures'].values()) for r in rows),
                cases_detail=rows)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in result.items() if k!='cases_detail'},ensure_ascii=False))


if __name__=='__main__':
    main()
