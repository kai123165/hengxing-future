"""Verify a stored requirement against the live pipeline and retain the full result."""
import argparse
import asyncio
import json
from pathlib import Path
import sqlite3
from time import perf_counter
from uuid import uuid4

import httpx

ROOT=Path(__file__).resolve().parents[1]


async def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-run',required=True)
    parser.add_argument('--fresh',action='store_true')
    parser.add_argument('--live',action='store_true',required=True)
    parser.add_argument('--deadline',type=int,default=600)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    with sqlite3.connect((ROOT/'backend/data/travel.sqlite3').as_uri()+'?mode=ro',uri=True) as db:
        source=json.loads(db.execute("SELECT data FROM records WHERE kind='runs' AND id=?",(args.source_run,)).fetchone()[0])
    async with httpx.AsyncClient(base_url='http://127.0.0.1:8000',timeout=60,trust_env=False) as client:
        response=await client.get('/api/health');response.raise_for_status()
        session_id=source['session_id']
        if args.fresh:
            response=await client.post('/api/sessions');response.raise_for_status()
            session_id=response.json()['id']
        response=await client.post(f'/api/sessions/{session_id}/runs',json={
            'requirements':source['requirements'],'request_id':uuid4().hex})
        response.raise_for_status()
        run=response.json();run_id=run['id'];started=perf_counter();last=None
        print(json.dumps({'run_id':run_id,'source_run':args.source_run,'fresh':args.fresh}),flush=True)
        while run['status'] not in ('completed','failed','waiting_user','cancelled'):
            if perf_counter()-started>args.deadline:
                response=await client.post(f'/api/runs/{run_id}/commands/cancel');response.raise_for_status()
                break
            await asyncio.sleep(2)
            response=await client.get(f'/api/runs/{run_id}',params={'compact':'true'});response.raise_for_status()
            run=response.json()
            state=(run['status'],run.get('last_sequence'))
            if state!=last:
                print(json.dumps({'elapsed':round(perf_counter()-started,1),'status':state[0],'sequence':state[1]}),flush=True)
                last=state
        response=await client.get(f'/api/runs/{run_id}');response.raise_for_status();run=response.json()
        plans=run.get('plans',[])
        selected=next((p for p in plans if p['id']==run.get('selected_plan_id')),plans[-1] if plans else None)
        metrics=run.get('quality_metrics') or {}
        validation=selected['validation'] if selected else {'issues':[]}
        result={'scope':'live_model_and_tools','source_run_id':args.source_run,'fresh':args.fresh,
            'elapsed_seconds':round(perf_counter()-started,3),'run_id':run_id,'status':run['status'],
            'hard_failures':[i for i in validation['issues'] if i['status']=='fail'],
            'unknowns':sum(i['status']=='unknown' for i in validation['issues']),
            'quality_metrics':metrics,'run':run}
        args.output.parent.mkdir(parents=True,exist_ok=True)
        args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps({k:v for k,v in result.items() if k not in ('run','quality_metrics')},ensure_ascii=True),flush=True)
        print(json.dumps(metrics,ensure_ascii=True),flush=True)
        if run['status']!='completed' or selected is None or result['hard_failures']:raise SystemExit(1)


if __name__=='__main__':asyncio.run(main())
