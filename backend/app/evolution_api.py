"""Local control plane for immutable cases, candidate policies and paired trials."""
import asyncio
from typing import Literal
from fastapi import APIRouter,HTTPException
from pydantic import BaseModel,Field
from .evolution import baseline,freeze_case,PolicyDraft,create_policy,promote,rollback


class CaseRequest(BaseModel):
    run_id:str
    split:Literal['development','holdout']
    version:int|None=Field(default=None,ge=1)


class ProposalRequest(BaseModel):
    parent_id:str='base-v1'
    case_ids:list[str]=Field(min_length=1,max_length=12)


class CandidateRequest(ProposalRequest):
    spec:PolicyDraft


class EvaluationRequest(BaseModel):
    policy_id:str
    case_ids:list[str]=Field(min_length=1,max_length=12)
    repeats:int=Field(default=2,ge=1,le=5)
    max_latency_ratio:float=Field(default=1.0,gt=0,le=1)
    max_token_ratio:float=Field(default=1.0,gt=0,le=1)


class PromotionRequest(BaseModel):
    policy_id:str
    evaluation_id:str
    expected_active_id:str


class RollbackRequest(BaseModel):
    transport_mode:Literal['rail','driving']
    data_scope:Literal['real','simulated','unknown']
    expected_active_id:str


class AutoRequest(BaseModel):
    threshold:int=Field(default=2,ge=2,le=20)
    max_development:int=Field(default=3,ge=1,le=12)
    repeats:int=Field(default=2,ge=2,le=5)
    auto_promote:bool=True
    failure_code:str|None=None


def router(store,lab,*,history_only=False):
    api=APIRouter(prefix='/api/evolution')

    @api.get('')
    def overview():
        auto_readiness = None
        if not history_only:
            from .evolution_auto import readiness
            baseline(store)
            auto_readiness=readiness(store)
        cases=[{k:c[k] for k in ('id','run_id','split','signature','data_scope','transport_mode','requirements','content_hash')} for c in store.list('evolution_cases')]
        evaluations=[]
        for record in store.list('policy_evaluations'):
            evaluations.append({**{k:v for k,v in record.items() if k!='rows'},
                'rows':[{k:r[k] for k in ('case_id','split','repeat','arm','policy_id','metrics','conditions_hash','failure','diagnostic') if k in r} for r in record['rows']]})
        with store.lock:
            available=[dict(row) for row in store.db.execute("SELECT p.id,json_extract(p.data,'$.plan.version') AS version,json_extract(p.data,'$.run_id') AS run_id, json_extract(p.data,'$.plan.summary') AS title FROM records p WHERE p.kind='plans' ORDER BY p.rowid DESC LIMIT 40")]
        return dict(policies=store.list('execution_policies'),cases=cases,evaluations=evaluations,
            deployments=store.list('policy_deployments'),history=store.list('policy_deployment_history'),jobs=store.list('evolution_jobs'),available_runs=available,
            lessons=store.list('policy_lessons'),auto_runs=store.list('evolution_auto_runs'),auto_readiness=auto_readiness)

    @api.get('/replay')
    def replay():
        from .evolution_replay import build_replay
        return build_replay(store)

    @api.post('/cases')
    def add_case(body:CaseRequest):
        try:return freeze_case(store,body.run_id,body.split,body.version)
        except ValueError as error:raise HTTPException(409,str(error)) from None

    def proposal_cases(body):
        baseline(store);parent=store.get('execution_policies',body.parent_id)
        cases=[store.get('evolution_cases',id) for id in body.case_ids]
        if any(c['split']!='development' for c in cases):raise HTTPException(409,'留出案例不能用于提出策略')
        if len({(c['transport_mode'],c['data_scope']) for c in cases})!=1:raise HTTPException(409,'请选择相同交通方式与来源的开发案例')
        if parent['transport_mode'] not in ('any',cases[0]['transport_mode']) or parent['data_scope'] not in ('any',cases[0]['data_scope']):raise HTTPException(409,'父策略与开发案例范围不同')

    @api.post('/policies')
    def candidate(body:CandidateRequest):
        proposal_cases(body)
        try:return create_policy(store,body.parent_id,body.spec.model_dump(),body.case_ids)
        except ValueError as error:raise HTTPException(409,str(error)) from None

    @api.post('/propose')
    async def propose_policy(body:ProposalRequest):
        proposal_cases(body)
        return lab.submit('propose',body.model_dump())

    @api.post('/evaluate')
    async def evaluate(body:EvaluationRequest):
        policy=store.get('execution_policies',body.policy_id)
        if not policy['parent_id']:raise HTTPException(409,'请选择有父版本的候选策略')
        cases=[store.get('evolution_cases',id) for id in body.case_ids]
        if any((c['data_scope'],c['transport_mode'])!=(policy['data_scope'],policy['transport_mode']) for c in cases):raise HTTPException(409,'评测案例与策略范围不同')
        if any(c['split']=='holdout' and c['signature'] in policy['development_signatures'] for c in cases):raise HTTPException(409,'留出案例已参与策略开发')
        return lab.submit('evaluate',body.model_dump())

    @api.get('/evaluations/{id}')
    def evaluation(id:str):return store.get('policy_evaluations',id)

    @api.post('/promote')
    def promote_policy(body:PromotionRequest):
        try:return promote(store,body.policy_id,body.evaluation_id,body.expected_active_id)
        except ValueError as error:raise HTTPException(409,str(error)) from None

    @api.post('/rollback')
    def rollback_policy(body:RollbackRequest):
        try:return rollback(store,body.transport_mode,body.data_scope,body.expected_active_id)
        except ValueError as error:raise HTTPException(409,str(error)) from None

    @api.post('/auto')
    async def auto_evolve(body:AutoRequest):
        from .evolution_auto import start
        return start(store,lab,**body.model_dump())

    @api.post('/jobs/{id}/cancel')
    async def cancel(id:str):
        task=lab.jobs.get(id)
        if task is None:raise HTTPException(409,'该评测任务已经结束')
        task.cancel();await asyncio.gather(task,return_exceptions=True)
        return store.get('evolution_jobs',id)

    if history_only:
        # Preserve past evaluations and allow undoing an existing deployment.
        api.routes[:] = [route for route in api.routes if 'GET' in route.methods or route.path.endswith('/rollback')]
    return api
