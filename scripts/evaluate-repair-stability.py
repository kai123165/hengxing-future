"""Repeat saved-evidence checks, or run fixed cases against the live local API."""
import argparse
import asyncio
import json
from pathlib import Path
import sqlite3
import statistics
import sys
from time import perf_counter
from uuid import uuid4

import httpx

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from backend.app.contracts import Plan,Evidence
from backend.app.journey_time import normalize,solve_with_fallback
from backend.app.opening_hours import attach_windows
from backend.app.places import resolve_places
from backend.app.validator import validate
from backend.app.loop import fingerprint


def replay_cases(limit):
    database=ROOT/'backend/data/travel.sqlite3'
    cases=[]
    with sqlite3.connect(database.as_uri()+'?mode=ro',uri=True) as db:
        rows=db.execute("SELECT data FROM records WHERE kind='runs' ORDER BY rowid DESC").fetchall()
        for raw, in rows:
            run=json.loads(raw)
            if not run.get('requirements') or run.get('simple'):
                continue
            record=db.execute("SELECT data FROM records WHERE kind='plans' AND json_extract(data,'$.run_id')=? ORDER BY CAST(json_extract(data,'$.plan.version') AS INTEGER) LIMIT 1",(run['id'],)).fetchone()
            if record is None:
                continue
            first=json.loads(record[0])
            evidence=[json.loads(row[0]) for row in db.execute("SELECT data FROM records WHERE kind='evidence' AND json_extract(data,'$.run_id')=?",(run['id'],))]
            cases.append({'id':run['id'],'plan':first['plan'],'evidence':evidence,'baseline':first['validation']})
            if len(cases)==limit:
                break
    return cases


def replay(case):
    plan=Plan.model_validate(case['plan'])
    evidence=[Evidence.model_validate(row) for row in case['evidence']]
    candidate=normalize(resolve_places(plan,evidence),plan.requirements)
    candidate=attach_windows(candidate,evidence)
    candidate=solve_with_fallback(candidate,candidate.requirements)
    report=validate(candidate,candidate.requirements,evidence)
    return {'status':report['status'],'signature':fingerprint(candidate),
            'hard_failures':sum(i['status']=='fail' for i in report['issues']),
            'unknowns':sum(i['status']=='unknown' for i in report['issues']),
            'model_calls':0,'tool_calls':0,'scope':'saved_plan_constraint_replay'}


async def live(client,case,deadline):
    session=(await client.post('/api/sessions')).json()
    response=await client.post(f'/api/sessions/{session["id"]}/runs',json={
        'requirements':case['requirements'],'request_id':uuid4().hex})
    response.raise_for_status()
    run=response.json()
    started=perf_counter()
    while run['status'] not in ('completed','failed','waiting_user','cancelled'):
        if perf_counter()-started>deadline:
            response=await client.post(f'/api/runs/{run["id"]}/commands/cancel')
            response.raise_for_status()
            run=response.json()
            break
        await asyncio.sleep(1)
        response=await client.get(f'/api/runs/{run["id"]}')
        response.raise_for_status()
        run=response.json()
    plans=run.get('plans',[])
    selected=next((p for p in plans if p['id']==run.get('selected_plan_id')),plans[-1] if plans else None)
    validation=selected['validation'] if selected else {'issues':[]}
    metrics=run.get('quality_metrics') or {}
    return {'run_id':run['id'],'status':run['status'],'scope':'live_model_and_tools',
            'signature':fingerprint(Plan.model_validate(selected['plan'])) if selected else run.get('failure',{}).get('code'),
            'generated':metrics.get('generated',False),'fully_verified':metrics.get('fully_verified',False),
            'hard_failures':sum(i['status']=='fail' for i in validation['issues']),
            'unknowns':sum(i['status']=='unknown' for i in validation['issues']),
            'repair_rounds':(metrics.get('repair_summary') or {}).get('rounds',0),
            'model_calls':metrics.get('model_calls'),'tool_calls':metrics.get('tool_calls'),
            'token_usage':metrics.get('model_token_usage'),'failure':(run.get('failure') or {}).get('code')}


async def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--mode',choices=('replay','live'),default='replay')
    parser.add_argument('--cases',type=Path,help='JSON array with id, split and requirements for each live case')
    parser.add_argument('--repeat',type=int,default=3)
    parser.add_argument('--limit',type=int,default=6)
    parser.add_argument('--deadline',type=float,default=600)
    parser.add_argument('--url',default='http://127.0.0.1:8000')
    parser.add_argument('--output',type=Path,default=ROOT/'artifacts/repair-stability/results.json')
    args=parser.parse_args()
    if args.repeat<2:
        parser.error('repeat must be at least 2 to measure repeated outcomes')
    if args.mode=='live' and args.cases is None:
        parser.error('live evaluation requires a fixed --cases JSON file')
    cases=json.loads(args.cases.read_text(encoding='utf-8')) if args.cases else replay_cases(args.limit)
    cases=cases[:args.limit]
    rows=[]
    async with httpx.AsyncClient(base_url=args.url,timeout=30) as client:
        for index,case in enumerate(cases):
            for repeat in range(args.repeat):
                started=perf_counter()
                row=await live(client,case,args.deadline) if args.mode=='live' else replay(case)
                row.update(case_id=case['id'],split=case.get('split','development' if index<len(cases)-2 else 'reserved_replay'),
                           repeat=repeat+1,elapsed_seconds=round(perf_counter()-started,4))
                rows.append(row)
                print(json.dumps(row,ensure_ascii=True),flush=True)
    groups=[]
    for case in cases:
        samples=[row for row in rows if row['case_id']==case['id']]
        groups.append({'case_id':case['id'],'split':samples[0]['split'],'samples':len(samples),
                       'same_status':len({r['status'] for r in samples})==1,
                       'same_plan':len({r['signature'] for r in samples})==1,
                       'median_seconds':statistics.median(r['elapsed_seconds'] for r in samples),
                       'max_seconds':max(r['elapsed_seconds'] for r in samples)})
    result={'mode':args.mode,'sample_count':len(rows),'cases':groups,'samples':rows,
            'scope_note':'Replay measures saved-input solver consistency. Live mode measures model/tool variability. Reserved replay inputs do not establish model generalization.'}
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(str(args.output))


if __name__=='__main__':
    asyncio.run(main())
