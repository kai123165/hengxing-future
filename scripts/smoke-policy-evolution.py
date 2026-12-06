"""Exercise the local evolution API with real model calls and frozen MCP evidence."""
import argparse
import json
from pathlib import Path
import time
import httpx


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--base-url',default='http://127.0.0.1:8000')
    parser.add_argument('--evaluate',action='store_true',help='Also run one baseline/candidate pair; this cannot qualify for activation')
    parser.add_argument('--policy-id',help='Reuse an existing candidate without another proposal model call')
    parser.add_argument('--output',type=Path,default=Path('artifacts/evolution/live-smoke.json'))
    args=parser.parse_args()
    result={'scope':'real_model_proposal_and_optional_frozen_evidence_pair','automatic_activation':False}
    args.output.parent.mkdir(parents=True,exist_ok=True)
    def save():args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    with httpx.Client(base_url=args.base_url,timeout=45,trust_env=False) as client:
        def request(path,body=None):
            response=client.get('/api/evolution'+path) if body is None else client.post('/api/evolution'+path,json=body)
            response.raise_for_status();return response.json()
        def wait_job(job,deadline=360):
            started=time.perf_counter()
            while job['status'] in ('queued','running'):
                if time.perf_counter()-started>deadline:
                    job=request('/jobs/'+job['id']+'/cancel',{});break
                time.sleep(1)
                job=next(j for j in request('')['jobs'] if j['id']==job['id'])
            return job
        request('')
        sources=[('b0b69f19919249e191ba1c99f1c3f95b','development'),
                 ('22f3d33f0dd043309f9cd57f18e25996','holdout'),
                 ('14180a461167458daecb00e568ba86ed','holdout')]
        cases=[request('/cases',{'run_id':id,'split':split,'version':1}) for id,split in sources]
        result['cases']=[{k:c[k] for k in ('id','run_id','split','content_hash','data_scope')} for c in cases]
        if args.policy_id:
            result['proposal_job']={'status':'reused','policy_id':args.policy_id}
            policy_id=args.policy_id
        else:
            job=request('/propose',{'parent_id':'base-v1','case_ids':[cases[0]['id']]})
            result['proposal_job_id']=job['id'];save()
            job=wait_job(job);result['proposal_job']=job;save()
            if job['status']!='completed':
                print(json.dumps({'proposal_status':job['status'],'error':job.get('error')},ensure_ascii=True));return
            policy_id=job['policy_id']
        result['policy']=next(p for p in request('')['policies'] if p['id']==policy_id);save()
        if args.evaluate:
            job=request('/evaluate',{'policy_id':policy_id,'case_ids':[cases[0]['id']],'repeats':1})
            result['evaluation_job_id']=job['id'];save()
            job=wait_job(job);result['evaluation_job']=job
            if job.get('evaluation_id'):result['evaluation']=request('/evaluations/'+job['evaluation_id'])
        result['deployments_after']=request('')['deployments'];save()
        print(json.dumps({'proposal_status':result['proposal_job']['status'],'policy_id':result['policy']['id'],
            'evaluation_status':result.get('evaluation_job',{}).get('status'),
            'verdict':result.get('evaluation',{}).get('verdict'),
            'metrics':[{k:r[k] for k in ('arm','metrics')} for r in result.get('evaluation',{}).get('rows',[])],
            'automatic_activation':False},ensure_ascii=True))


if __name__=='__main__':main()
