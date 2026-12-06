import asyncio, os, json
from contextlib import asynccontextmanager
from pathlib import Path
from datetime import date, datetime, timezone, timedelta
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ConfigDict, ValidationError
from typing import Literal
from .contracts import DestinationLocation, Requirements, RequirementsDraft, WeatherQuery, RouteDecision, ToolConfig, TrainQueryDraft, ServiceQuery, QueryRequest, TaskCapability
from .store import Store, uid, now
from .adapters import CloudModel, ToolGateway, discover
from .supervisor import Supervisor
from .scheduler import Scheduler, Registry, Engine
from .coordinator import Coordinator, TERMINAL
from .intake import interpret, collect, trip_location_issue, province_recommendation
from .intent_adaptation import trace as intent_trace, pace as intent_pace, requirement_notes
from .conversation import context, history, planning_requested, recall_reply, attach_trip_card, status_reply, memory_view
from .conflicts import public_question,last_conflict_run,conflict_reply,is_conflict_followup,session_view

load_dotenv(Path(__file__).resolve().parents[2]/'.env')
data=Path(os.getenv('TRAVEL_DATA_DIR',Path(__file__).resolve().parents[1]/'data'))
store=Store(data/'travel.sqlite3')
model=CloudModel(); registry=Registry(store)
coordinator=Coordinator(store,Supervisor(model),Scheduler(Engine(ToolGateway(model),str(data/'checkpoints.sqlite3')),registry))
from .evolution_runner import EvolutionLab
async def evaluation_idle():
    while coordinator.jobs:
        await asyncio.gather(*(asyncio.shield(task) for task in list(coordinator.jobs.values())),return_exceptions=True)
evolution_lab=EvolutionLab(store,model,evaluation_idle)
locks={}

def lock(id): return locks.setdefault(id,asyncio.Lock())

async def verify_destination(session, destination):
    if not destination:return None,None
    destination=province_recommendation(destination)[0] or destination
    cached=session.get('destination_resolution')
    if cached and cached['input_name']==destination:return DestinationLocation.model_validate(cached),None
    from .destinations import resolve_destination
    return await resolve_destination(destination,store.list('tools'),coordinator.scheduler.engine.gateway)


async def collect_trip(session,result,message_id,today):
    existing=session.get('requirements_draft') or session.get('requirements') or {}
    destination=(result.requirements.destination if result.requirements else None) or existing.get('destination')
    override,note=province_recommendation(destination) if destination else (None,'')
    location,issue=await verify_destination(session,override or destination)
    session['destination_resolution']=location.model_dump(mode='json') if location else None
    return collect(session,result,message_id,today,location=location,destination_issue=issue,
        destination_override=override,destination_note=note)

@asynccontextmanager
async def lifespan(app):
    from .platform import seed
    seed(store);registry.reset()
    await coordinator.scheduler.engine.start()
    if os.getenv('TRAVEL_BOOTSTRAP','1')=='1':
        from .integrations import bootstrap
        await bootstrap(store)
    for run in store.list('runs'):
        if run['status'] not in TERMINAL:
            run['status']='failed'; store.put('runs',run)
            store.emit(run['id'],'run.failed','scheduler','failed','后端已重启，上次执行中断，请重新运行')
    for job in store.list('evolution_jobs'):
        if job['status'] in ('queued','running'):
            job.update(status='interrupted',finished_at=now());store.put('evolution_jobs',job)
    for auto in store.list('evolution_auto_runs'):
        if auto['status'] in ('submitted','evaluating'):
            auto.update(status='interrupted',finished_at=now());store.put('evolution_auto_runs',auto)
    yield
    tasks=list(coordinator.jobs.values())
    for task in tasks: task.cancel()
    if tasks: await asyncio.gather(*tasks,return_exceptions=True)
    await evolution_lab.close()
    await coordinator.scheduler.engine.close()

app=FastAPI(title='衡行未来 API',lifespan=lifespan)
from .evolution_api import router as evolution_router
app.include_router(evolution_router(store,evolution_lab,history_only=True))

@app.middleware('http')
async def local_guard(request,call_next):
    from urllib.parse import urlparse
    origin=request.headers.get('origin')
    if origin and urlparse(origin).hostname not in ('127.0.0.1','localhost'):
        return PlainTextResponse('Local access only',status_code=403)
    return await call_next(request)

@app.exception_handler(KeyError)
async def missing(request,exc): return PlainTextResponse('记录不存在',status_code=404)
@app.exception_handler(RuntimeError)
async def service_error(request,exc): return PlainTextResponse('服务调用失败。请检查模型名称、兼容接口与后端凭据配置。',status_code=502)

@app.exception_handler(ValidationError)
async def validation_error(request,exc):
    return PlainTextResponse('需求字段格式未能正确识别，请检查日期、人数、房间数与预算后重试。',status_code=422)

@app.exception_handler(ValueError)
async def invalid(request,exc): return PlainTextResponse('参数有误，请检查日期、人数、房间数、预算或工具配置。',status_code=422)

@app.get('/api/health')
def health():
    from .planning_solver import ENGINE
    return dict(status='ok',planning_engine=ENGINE,model_configured=all(os.getenv(k) for k in ('MODEL_BASE_URL','MODEL_NAME','MODEL_API_KEY')),mode='live',voice_input='deepseek' if os.getenv('MODEL_BASE_URL','').rstrip('/')=='https://api.deepseek.com/v1' and os.getenv('MODEL_API_KEY') else 'browser')
@app.post('/api/voice/transcribe')
async def transcribe(request:Request):
    from .voice import transcribe_audio
    from urllib.parse import urlparse
    if urlparse(os.getenv('MODEL_BASE_URL','')).hostname!='api.deepseek.com':raise HTTPException(409,'当前模型供应商未配置语音转写，可使用系统语音输入。')
    data=bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data)>8*1024*1024:raise HTTPException(413,'录音过大，请控制在两分钟内。')
    return await transcribe_audio(bytes(data))

@app.get('/api/sessions')
def sessions(summary:bool=False,roadbooks:bool=False):
    legacy={r['session_id'] for r in store.list('runs') if r.get('mode')=='demo'}
    items=[s for s in store.list('sessions') if s['id'] not in legacy]
    if not summary: return items
    facts = store.roadbook_summaries({
        message['plan_id'] for session in items for message in session['messages']
        if message.get('kind')=='report' and message.get('plan_id')
    }) if roadbooks else {}
    def report_summary(message):
        result={k:(v[:120] if k=='text' else v) for k,v in message.items() if k in ('id','role','text','kind','plan_id','created_at')}
        if message.get('plan_id') in facts:
            result['roadbook']=facts[message['plan_id']]
        return result
    return [dict(id=s['id'],title=s['title'],created_at=s['created_at'],run_id=s.get('run_id'),message_count=len(s['messages']),
        messages=[report_summary(m) for m in s['messages'] if m.get('kind')=='report']) for s in items]
@app.post('/api/sessions')
def create(): return store.put('sessions',dict(id=uid(),title='新的旅行对话',created_at=now(),messages=[],requirements=None,run_id=None,trip_card=None,trip_focus=False))
@app.get('/api/sessions/{id}')
def session(id:str): return session_view(store,store.get('sessions',id))

@app.get('/api/sessions/{id}/memory')
def session_memory(id:str):return memory_view(store.get('sessions',id))

@app.delete('/api/sessions/{id}/memory')
async def clear_session_memory(id:str):
    async with lock(id):
        s=store.get('sessions',id)
        s['memory_reset_after']=s['messages'][-1]['id'] if s['messages'] else None
        s['agent_memory_epoch']=uid()
        for item in store.list('agent_memory'):
            if item.get('session_id')==id:store.delete('agent_memory',item['id'])
        s.update(trip_card=None,query_card=None,trip_focus=False)
        store.put('sessions',s)
        return memory_view(s)

@app.delete('/api/sessions/{id}')
async def delete_session(id:str):
    async with lock(id):
        store.get('sessions',id)
        run_ids,_,threads=store.session_records(id)
        jobs=[]
        for run_id in run_ids:
            job=coordinator.jobs.get(run_id)
            if job is not None:
                jobs.append(job)
                if not job.done():await coordinator.command(run_id,'cancel')
        if jobs:await asyncio.gather(*jobs,return_exceptions=True)
        saver=coordinator.scheduler.engine.saver
        if saver is not None:
            for thread in threads:await saver.adelete_thread(thread)
        store.delete_session(id)
        from .repair_memory import export_local
        try:
            export_local(store)
        except OSError:
            pass
        return {'deleted':True,'session_id':id}

class Message(BaseModel):
    model_config=ConfigDict(extra="forbid")
    text:str=Field(min_length=1,max_length=10000)
    mode:Literal['live']='live'

@app.post('/api/sessions/{id}/messages')
async def message(id:str,body:Message):
    async with lock(id):
        s=store.get('sessions',id)
        m=store.message(id,'user',body.text)
        active=store.get('runs',s['run_id']) if s.get('run_id') else None
        current=datetime.now(timezone(timedelta(hours=8))).date().isoformat()
        latest=store.get('sessions',id)
        last_report=next((msg for msg in reversed(latest['messages']) if msg.get('kind')=='report'),None)
        saved_plan=store.get('plans',last_report['plan_id'])['plan'] if last_report else None
        if is_conflict_followup(body.text):
            source=last_conflict_run(store,latest,active)
            if source:
                latest['last_route']={'intent':'conflict_question','planning_action':'none'};store.put('sessions',latest)
                store.message(id,'assistant',conflict_reply(store,source),kind='conflict',run_id=source['id'])
                return session_view(store,store.get('sessions',id))
        if active and active.get('question'):active={**active,'question':public_question(store,active)}
        result=await interpret(model,latest,body.text,current,active,saved_plan)
        # A run may finish while the router is awaiting the cloud. Reload before
        # changing state so its messages and report are never overwritten.
        latest=store.get('sessions',id)
        active=store.get('runs',latest['run_id']) if latest.get('run_id') else None
        if (result and result.intent == 'needs_clarification' and result.trip_clarification
                and result.planning_evidence.strip() and result.planning_evidence.strip() in body.text):
            latest['intent_trace'] = intent_trace(body.text, result)
            latest['last_route'] = {'intent': result.intent, 'planning_action': 'none'}
            store.put('sessions', latest)
            store.message(id, 'assistant', result.trip_clarification, kind='chat')
            return session_view(store, store.get('sessions', id))
        is_trip=planning_requested(result,latest,body.text)
        latest['trip_card']=None
        latest['query_card']=None
        latest['intent_trace']=intent_trace(body.text,result)
        latest['trip_focus']=is_trip
        latest['last_route']={'intent':result.intent if result else 'chat','planning_action':result.planning_action if is_trip else 'none'}
        store.put('sessions',latest)
        if is_trip:
            if active and active['status'] not in TERMINAL:
                await coordinator.command(active['id'],'cancel')
                latest=store.get('sessions',id)
            req,reply=await collect_trip(latest,result,m['id'],current)
            saved=store.get('sessions',id)
            for key in ('requirements_draft','requirement_sources','intent_requirement_quotes','collecting_requirements','requirements',
                        'pending_question','requirement_version','destination_resolution'):
                if key in latest: saved[key]=latest[key]
            draft=saved.get('requirements_draft') or {}
            trace=intent_trace(body.text,result)
            if not trace['destination']['input'] and draft.get('destination'):
                trace['destination'].update(input=draft['destination'], normalized=draft['destination'])
            saved['intent_trace']={**trace,
                'preferences_after':list(draft.get('preferences') or []),
                'requirements':requirement_notes(draft,result,body.text,trace['destination'],saved),
                'pace':intent_pace(draft.get('preferences'),draft.get('hard_constraints'))}
            store.put('sessions',saved)
            attach_trip_card(store,id,reply,'confirm' if req else 'trip_options')
        elif result and result.intent=='cancel_planning':
            if active and active['status'] not in TERMINAL:await coordinator.command(active['id'],'cancel')
            latest=store.get('sessions',id);latest.update(trip_card=None,trip_focus=False,collecting_requirements=False,pending_question=None);store.put('sessions',latest)
            store.message(id,'assistant','已停止旅行规划。之前说过的条件仍保存在这段对话中，我们可以继续聊其他话题。',kind='chat')
        elif result and result.intent=='conflict_question':
            source=last_conflict_run(store,latest,active)
            reply=conflict_reply(store,source) or '这段对话中还没有保存具体的冲突诊断，暂时无法判断原因。'
            store.message(id,'assistant',reply,kind='conflict',run_id=source['id'] if source else None)
        elif result and result.intent=='run_status_query':
            store.message(id,'assistant',status_reply(active),kind='chat')
        elif result and result.intent=='trip_question' and result.recall_fields:
            store.message(id,'assistant',recall_reply(latest,result.recall_fields),kind='memory')
        elif result and result.intent=='simple_query' and result.query_form:
            if active and active['status'] not in TERMINAL:
                store.message(id,'assistant','当前任务还在进行，请等待结束或取消后再开始新查询。',kind='chat')
            else:
                form=result.query_form
                other=[q.model_dump() for q in result.query.requests if q.capability!='traffic' and not (q.capability=='weather' and form.include_weather and form.destination and form.destination.removesuffix('市') in q.question)] if isinstance(result.query,ServiceQuery) else []
                msg=store.message(id,'assistant','确认一下出发地、目的地和乘车日期，就可以开始查询。',kind='query_options')
                latest=store.get('sessions',id)
                latest['query_card']={'message_id':msg['id'],'values':form.model_dump(mode='json'),'other_requests':other}
                store.put('sessions',latest)
        elif result and result.intent=='simple_query' and result.query_clarification:
            store.message(id,'assistant',result.query_clarification,kind='chat')
        elif result and result.intent=='simple_query' and result.query:
            if active and active['status'] not in TERMINAL:
                store.message(id,'assistant','当前正在处理这段对话中的查询或规划。可以等本轮结束后继续，也可以先取消本轮任务再查询。',kind='chat')
            else:
                result.query.source_message_ids.append(m['id'])
                launch_query(id,result.query,uid())
                store.message(id,'assistant',f'正在通过高德查询{result.query.city}天气。' if isinstance(result.query,WeatherQuery) else '正在安排专项查询，稍后为你汇总结果。',kind='chat')
        else:
            memory=context(latest,active,saved_plan);memory['today']=current
            reply=await model.chat(history(latest),memory)
            store.message(id,'assistant',reply,kind='chat')
        return session_view(store,store.get('sessions',id))

@app.delete('/api/sessions/{id}/trip-card')
async def dismiss_trip_card(id:str):
    async with lock(id):
        s=store.get('sessions',id);s.update(trip_card=None,trip_focus=False);store.put('sessions',s)
        return s


class QuerySelection(TrainQueryDraft):
    model_config=ConfigDict(extra='forbid')
    origin:str=Field(min_length=1,max_length=80)
    destination:str=Field(min_length=1,max_length=80)
    date:date
    request_id:str=Field(min_length=1,max_length=100)
    expected_message_id:str


@app.post('/api/sessions/{id}/queries')
async def select_query(id:str,body:QuerySelection):
    async with lock(id):
        s=store.get('sessions',id)
        for previous in store.list('runs'):
            if previous['session_id']==id and previous['request_id']==body.request_id: return previous
        card=s.get('query_card')
        if not card or card['message_id']!=body.expected_message_id or not s['messages'] or s['messages'][-1]['id']!=body.expected_message_id:
            raise HTTPException(409,'查询条件已更新，请使用最新的查询卡。')
        if body.origin==body.destination: raise HTTPException(422,'出发地和目的地不能相同。')
        if issue:=trip_location_issue(body.origin,body.destination):raise HTTPException(422,issue)
        if body.date<datetime.now(timezone(timedelta(hours=8))).date(): raise HTTPException(422,'请选择今天或未来的乘车日期。')
        if s.get('run_id') and store.get('runs',s['run_id'])['status'] not in TERMINAL: raise HTTPException(409,'请先等待或取消当前任务。')
        if not health()['model_configured']: raise HTTPException(409,'请先配置云端模型。')
        requests=[QueryRequest(capability='traffic',question=f'查询{body.date}从{body.origin}到{body.destination}的单程车次、时刻、席别票价和余票，出行{body.people}人；能直达就不中转；先查同城合理站点的全部直达班次，仅在没有满足日期和人数的直达时查询合理中转。')]
        if body.include_weather: requests.append(QueryRequest(capability='weather',question=f'查询{body.destination}在{body.date}的天气预报；不覆盖该日期时说明范围。'))
        requests.extend(QueryRequest.model_validate(item) for item in card.get('other_requests',[]))
        if len(requests)>8: raise HTTPException(422,'单次最多查询八项，请减少组合查询。')
        msg=store.message(id,'user',f'查询 {body.date} · {body.origin} → {body.destination} · {body.people}人'+('，同时查询目的地天气' if body.include_weather else ''))
        s=store.get('sessions',id);s['query_draft']=body.model_dump(mode='json',exclude={'request_id','expected_message_id'});s['query_card']=None;store.put('sessions',s)
        run=launch_query(id,ServiceQuery(requests=requests,source_message_ids=[msg['id']]),body.request_id)
        store.message(id,'assistant','已确认查询条件，正在为你查询并汇总结果。',kind='chat')
        return run


@app.delete('/api/sessions/{id}/query-card')
async def dismiss_query_card(id:str):
    async with lock(id):
        s=store.get('sessions',id);s['query_card']=None;store.put('sessions',s)
        return s


class RequirementsSelection(BaseModel):
    model_config=ConfigDict(extra='forbid')
    values:RequirementsDraft
    expected_message_id:str|None=None

@app.post('/api/sessions/{id}/requirements')
async def select_requirements(id:str,body:RequirementsSelection):
    async with lock(id):
        s=store.get('sessions',id)
        last=s['messages'][-1]['id'] if s['messages'] else None
        if last!=body.expected_message_id: raise HTTPException(409,'对话条件已更新，请查看最新行程卡后重新选择。')
        if s.get('run_id') and store.get('runs',s['run_id'])['status'] not in TERMINAL: raise HTTPException(409,'请先等待或取消当前任务，再修改出行条件。')
        values=body.values.model_dump(mode='json',exclude_none=True)
        labels={'origin':'出发地','destination':'目的地','transport_mode':'交通方式','departure':'出发日期','returning':'返程日期','people':'人数','rooms':'房间数','budget_cents':'总预算'}
        summary='已选择：'+'，'.join(labels[k]+' '+(f'{v/100:g} 元' if k=='budget_cents' else {'rail':'公共交通（铁路）','driving':'自驾'}.get(v,str(v))) for k,v in values.items() if k in labels)
        if 'rental_car' in values:summary+='，'+('需要租车' if values['rental_car'] else '不需要租车')
        m=store.message(id,'user',summary)
        s=store.get('sessions',id)
        today=datetime.now(timezone(timedelta(hours=8))).date().isoformat()
        decision=RouteDecision(intent='trip_change',requirements=body.values)
        req,reply=await collect_trip(s,decision,m['id'],today)
        trace=intent_trace(summary,decision)
        draft=s.get('requirements_draft') or {}
        trace.update(planning_action='update', guard_ok=True,
                     preferences_after=draft.get('preferences') or [],
                     pace=intent_pace(draft.get('preferences'),draft.get('hard_constraints')),
                     requirements=requirement_notes(draft,decision,summary,trace['destination'],s))
        s['intent_trace']=trace
        store.put('sessions',s)
        attach_trip_card(store,id,reply,'confirm' if req else 'trip_options')
        return store.get('sessions',id)


class Start(BaseModel):
    model_config=ConfigDict(extra="forbid")
    requirements:Requirements
    request_id:str=Field(min_length=1,max_length=100)
    mode:Literal['live']='live'

def launch(id,req,request_id,retry_context=None):
    s=store.get('sessions',id)
    for r in store.list('runs'):
        if r['session_id']==id and r['request_id']==request_id: return r
    if s.get('run_id') and store.get('runs',s['run_id'])['status'] not in TERMINAL: raise HTTPException(409,'已有运行，请等待或取消')
    if city:=province_recommendation(req.destination)[0]:req.destination=city
    if issue:=trip_location_issue(req.origin,req.destination):raise HTTPException(422,issue)
    if req.departure<datetime.now(timezone(timedelta(hours=8))).date(): raise HTTPException(422,'请选择当前或未来的出行日期')
    if not health()['model_configured']: raise HTTPException(409,'请先配置云端模型环境变量')
    req.confirmed=True
    old=s.get('requirements')
    prior_req=store.get('runs',s['run_id']).get('requirements') if s.get('run_id') else None
    if not retry_context and prior_req:
        from .continuation import compatible
        if compatible(prior_req, req.model_dump(mode='json')):
            from .conflicts import latest_plan
            record=latest_plan(store,s['run_id'])
            if record:retry_context={'source_run_id':s['run_id'],'source_plan_id':record['id'],'issues':[i for i in record['validation']['issues'] if i['status']=='fail']}
    if old and {k:v for k,v in {'rental_car':False,**old}.items() if k not in ('confirmed','version','source_message_ids')} != req.model_dump(mode='json',exclude={'confirmed','version','source_message_ids'}): req.version=old['version']+1
    s['requirements']=req.model_dump(mode='json')
    s['destination_resolution']=req.destination_location.model_dump(mode='json') if req.destination_location else None
    s['confirmed_requirements']=s['requirements'].copy()
    s['trip_card']=None
    s['trip_focus']=False
    s['requirements_draft']={k:v for k,v in s['requirements'].items() if k in RequirementsDraft.model_fields}
    from .acceptance import compile_criteria
    s['acceptance_criteria']=compile_criteria(req)
    s['collecting_requirements']=False
    s['pending_question']=None
    s['requirement_version']=req.version
    if s['title']=='新的旅行对话': s['title']=f'{req.origin} → {req.destination} · {req.departure}'
    run=dict(id=uid(),session_id=id,requirements=s['requirements'],status='created',mode='live',request_id=request_id,created_at=now(),tool_snapshot=store.list('tools'),simple=False)
    from .platform import snapshot
    run['platform_snapshot']=snapshot(store)
    from .evolution import active_policy
    run['execution_policy']=active_policy(store,req.transport_mode)
    run['agent_memory_epoch']=s.get('agent_memory_epoch')
    if retry_context:run['retry_context']=retry_context
    store.put('runs',run); s['run_id']=run['id']; store.put('sessions',s); coordinator.start(run)
    return run

def launch_query(id,query,request_id):
    s=store.get('sessions',id)
    if s.get('run_id') and store.get('runs',s['run_id'])['status'] not in TERMINAL: raise HTTPException(409,'已有运行，请等待或取消')
    if not health()['model_configured']: raise HTTPException(409,'请配置云端模型')
    r=dict(id=uid(),session_id=id,query=query.model_dump(mode='json'),requirements=None,status='created',mode='live',request_id=request_id,created_at=now(),tool_snapshot=store.list('tools'),simple=True)
    from .platform import snapshot
    r['platform_snapshot']=snapshot(store)
    r['agent_memory_epoch']=s.get('agent_memory_epoch')
    store.put('runs',r);s['run_id']=r['id'];store.put('sessions',s);coordinator.start(r)
    return r

@app.post('/api/sessions/{id}/runs')
async def start(id:str,body:Start):
    async with lock(id):
        req=body.requirements
        session=store.get('sessions',id)
        for previous in store.list('runs'):
            if previous['session_id']==id and previous['request_id']==body.request_id:return previous
        if city:=province_recommendation(req.destination)[0]:req.destination=city
        if issue:=trip_location_issue(req.origin,req.destination):raise HTTPException(422,issue)
        req.destination=req.destination.strip()
        location,issue=await verify_destination(session,req.destination)
        if issue:raise HTTPException(422,issue)
        req.destination_location=location
        return launch(id,req,body.request_id)
@app.get('/api/runs/{id}')
def run(id:str,compact:bool=False):
    r=store.get('runs',id)
    if r.get('question'):r['question']=public_question(store,r)
    if compact:
        r.pop('tool_snapshot',None)
        r.pop('retry_context',None)
        if r.get('platform_snapshot'):
            snap=r.pop('platform_snapshot');r['platform_versions']={'agents':{a['id']:a['version'] for a in snap['agents']},'workflows':{w['id']:w['version'] for w in snap['workflows']},'settings':snap['settings']}
        r['events']=[{k:v for k,v in e.items() if k not in ('payload','decision')} for e in store.events(id)]
    else:
        r['events']=store.events(id);r['plans']=[p for p in store.list('plans') if p['run_id']==id]
    return r
@app.post('/api/runs/{id}/commands/{action}')
async def command(id:str,action:str):
    await coordinator.command(id,action); return store.get('runs',id)

class Response(BaseModel):
    question_id:str
    requirement_version:int
    budget_cents:int|None=Field(default=None,gt=0)
    accept:bool=False
    action:Literal['retry','adjust_budget','decline']|None=None
@app.post('/api/runs/{id}/responses')
async def respond(id:str,body:Response):
    r=store.get('runs',id)
    async with lock(r['session_id']):
        r=store.get('runs',id)
        if r['status']!='waiting_user' or r['question']['id']!=body.question_id or r['requirements']['version']!=body.requirement_version: raise HTTPException(409,'协商问题已过期')
        r['question']=public_question(store,r)
        action=body.action or ('adjust_budget' if body.accept else 'decline')
        if action=='decline':
            r['question']['resolved']=True;r['status']='completed';store.put('runs',r)
            store.message(r['session_id'],'assistant','已保留原出行条件，本次暂不生成未通过校验的路书。');return r
        if action not in {a['id'] for a in r['question'].get('actions',[])}:raise HTTPException(409,'此操作不适合当前冲突，请使用对应的调整方式。')
        req=Requirements.model_validate(r['requirements'])
        s=store.get('sessions',r['session_id'])
        if s.get('requirement_version',req.version)!=req.version:raise HTTPException(409,'出行条件已经更新，请使用最新条件重新确认。')
        if action=='retry' and body.budget_cents is not None and body.budget_cents!=req.budget_cents:raise HTTPException(422,'保留条件重试不会修改预算，请明确选择预算调整。')
        if action=='adjust_budget':
            if not r['question'].get('can_adjust_budget'):raise HTTPException(409,'本次冲突不能通过修改预算解除，请按具体原因调整或重新安排。')
            if body.budget_cents is None:raise HTTPException(422,'需要明确的新预算')
            if body.budget_cents<=req.budget_cents:raise HTTPException(422,'预算调整需高于当前预算；若想降低费用，请选择保留预算重新安排或调整行程。')
            if body.budget_cents<r['question'].get('planned_total_cents',0):raise HTTPException(422,'新预算仍低于当前方案已列费用，请提高预算或先调整方案。')
            req.budget_cents=body.budget_cents;req.version+=1
            text=f'明确同意将总预算调整为 {req.budget_cents/100:.2f} 元，其他出行条件不变，并重新核验全部冲突。'
        else:text='保留全部已确认出行条件，请针对上次列出的冲突重新安排并核验。'
        if req.departure<datetime.now(timezone(timedelta(hours=8))).date():raise HTTPException(422,'原出发日期已过去，请先调整出行日期。')
        if not health()['model_configured']:raise HTTPException(409,'请先配置云端模型。')
        req=Requirements.model_validate(req.model_dump())
        r['question']['resolved']=True;r['status']='cancelled';store.put('runs',r)
        message=store.message(r['session_id'],'user',text);req.source_message_ids=list(dict.fromkeys([*req.source_message_ids,message['id']]))
        retry_context={'issues':[i for i in r['question'].get('diagnostic',{}).get('issues',[]) if i.get('status')=='fail'],'previous_conflicts':r['question'].get('conflicts',[])}
        from .conflicts import latest_plan
        record=latest_plan(store,id)
        if record:retry_context.update(source_run_id=id,source_plan_id=record['id'])
        return launch(r['session_id'],req,uid(),retry_context)

@app.get('/api/runs/{id}/events')
async def events(id:str,request:Request,after:int=0,compact:bool=False):
    store.get('runs',id)
    try: cursor=max(after,int(request.headers.get('last-event-id','0').split(':')[-1]))
    except ValueError: raise HTTPException(400,'无效游标')
    async def stream():
        nonlocal cursor
        while not await request.is_disconnected():
            for event in store.events(id,cursor):
                cursor=event['sequence']
                visible={k:v for k,v in event.items() if k not in ('payload','decision')} if compact else event
                yield f'id: {cursor}\ndata: {json.dumps(visible,ensure_ascii=False)}\n\n'
            try:state=store.get('runs',id)['status']
            except KeyError:break
            if state in TERMINAL: break
            yield ': heartbeat\n\n'; await asyncio.sleep(.3)
    return StreamingResponse(stream(),media_type='text/event-stream',headers={'Cache-Control':'no-cache','X-Accel-Buffering':'no'})
@app.get('/api/plans/{id}')
def plan(id:str,route_view:bool=False):
    record=store.get('plans',id)
    version=record.get('document_format_version',1)
    from .report import DOCUMENT_FORMAT_VERSION
    if record.get('markdown') and (version<DOCUMENT_FORMAT_VERSION or not record.get('map_data')):
        from .contracts import Plan,Evidence
        from .report import render,render_simple,build_map_data
        parsed=Plan.model_validate(record['plan'])
        evidence=[Evidence.model_validate(e) for e in store.list('evidence') if e.get('run_id')==record['run_id']]
        if version<4:
            record['markdown']=render(parsed,record['validation'],evidence,enforce_quality=False)
        elif version<DOCUMENT_FORMAT_VERSION:
            from .report import refresh_source_section,refresh_rail_sections
            record['markdown']=refresh_source_section(record['markdown'],evidence)
            record['markdown']=refresh_rail_sections(record['markdown'],parsed)
        if version<6 and not record.get('simple_markdown'):
            record['simple_markdown']=render_simple(parsed,record.get('validation',{}),evidence,enforce_quality=False)
        if not record.get('map_data'):
            record['map_data']=build_map_data(parsed,record.get('validation',{}),evidence)
        record['document_format_version']=max(version,DOCUMENT_FORMAT_VERSION)
        store.put('plans',record)
    if route_view and record.get('map_data'):
        from .report import route_map_snapshot
        evidence=[e for e in store.list('evidence') if e.get('run_id')==record['run_id']]
        if record.get('plan'):
            from .contracts import Plan,Evidence
            from .route_itinerary import build_route_itinerary
            route_data=build_route_itinerary(Plan.model_validate(record['plan']),record.get('validation',{}),[Evidence.model_validate(e) for e in evidence])
        else:route_data=route_map_snapshot(record['map_data'],evidence)
        return record|{'route_map_data':route_data}
    return record
@app.get('/api/plans/{id}/markdown')
def markdown(id:str): return PlainTextResponse(plan(id).get('markdown','方案未通过校验，无可交付路书'))

from .route_map import RouteMapResolver
route_map_resolver=RouteMapResolver(store,ToolGateway(model))

@app.post('/api/plans/{id}/route-map/resolve')
async def resolve_route_map(id:str):
    record=plan(id,route_view=True)
    return await route_map_resolver.resolve(record.get('route_map_data') or record.get('map_data'))

@app.get('/api/plans/{id}/simple-markdown')
def simple_markdown(id:str): return PlainTextResponse(plan(id).get('simple_markdown','方案未通过校验，无可交付简化版路书'))

@app.get('/api/plans/{id}/quality')
def plan_quality(id:str):
    record=store.get('plans',id)
    return dict(plan_id=id,available=bool(record.get('quality')),quality=record.get('quality'),validation=record.get('validation'))
@app.get('/api/agents')
def agents(capability:TaskCapability|None=None,enabled_only:bool=False):
    from .platform import seed
    seed(store);result=[]
    for a in store.list('platform_agents'):
        if a['role']!='specialist' or capability and capability not in a['capabilities'] or enabled_only and not a['enabled']:continue
        from .adapters import tool_catalog
        domains=[capability] if capability else a['capabilities']
        from .adapters import tool_capability
        tools=[t['id'] for t in store.list('tools') if t['enabled'] and t['status']=='connected' and t['allowed_tools'] and any(tool_capability(d) in t['capabilities'] and tool_catalog(d,[t]) for d in domains) and (not a['tool_ids'] or t['id'] in a['tool_ids'])]
        result.append(dict(id=a['id'],name=a['name'],version=a['version'],enabled=a['enabled'],capabilities=a['capabilities'],tools=tools,available=a['enabled'] and (bool(tools) or 'knowledge' in a['capabilities'])))
    return result
@app.get('/api/tools')
def tools(): return store.list('tools')
@app.put('/api/tools/{id}')
def save_tool(id:str,body:ToolConfig):
    if id!=body.id: raise HTTPException(422,'ID 不匹配')
    if any(t['id']!=id and t['url']==body.url for t in store.list('tools')): raise HTTPException(409,'服务地址重复')
    old=next((t for t in store.list('tools') if t['id']==id),None)
    body.version=old.get('version',1)+1 if old else 1
    body.status='configured'; body.discovered=[]
    if old and (old['url'],old['credential_env'],old.get('auth_mode','bearer'))==(body.url,body.credential_env,body.auth_mode): body.status=old['status']; body.discovered=old['discovered']
    allowed={t['name'] for t in body.discovered}
    if not set(body.allowed_tools)<=allowed: raise HTTPException(422,'只允许启用已发现的工具')
    return store.put('tools',body.model_dump())
@app.delete('/api/tools/{id}')
def delete_tool(id:str): store.delete('tools',id); return {'ok':True}
@app.post('/api/tools/{id}/connect')
async def connect_tool(id:str):
    t=store.get('tools',id)
    try:
        t['discovered']=await asyncio.wait_for(discover(t),40); t['status']='connected'
    except Exception:
        t['status']='error'
    store.put('tools',t); return t

class ExperienceAction(BaseModel):
    expected_revision: int = Field(ge=1)


@app.get('/api/experiences')
def experiences():
    cases = store.list('experience_cases')
    validations = {v['id']: v for v in store.list('experience_validations')}
    versions = store.list('experience_versions')
    uses = store.list('experience_usage')
    evaluations = store.list('policy_evaluations')
    archived = [{
        'id': policy['id'], 'title': policy['spec']['title'], 'version': policy['version'],
        'hypothesis': policy['spec']['hypothesis'],
        'case_ids': policy.get('development_case_ids', []),
        'observations': [result for evaluation in evaluations if evaluation['candidate_id'] == policy['id']
                         for result in (evaluation.get('verdict') or {}).get('reasons', [])],
    } for policy in store.list('execution_policies') if policy.get('parent_id')]
    return {'records': [{**e, 'revision': e.get('revision', 1),
                         'source_cases': [c for c in cases if c['experience_id'] == e['id']],
                         'versions': [v for v in versions if v['experience_id'] == e['id']],
                         'usage': [u for u in uses if u['experience_id'] == e['id']],
                         'validation': validations.get(e.get('validation_id'))}
                        for e in store.list('experiences')],
            'journal': store.list('repair_journal'), 'archived': archived}


@app.get('/api/experiences/document')
def experience_document():
    from .repair_memory import markdown
    return PlainTextResponse(markdown(store), media_type='text/markdown',
                             headers={'Content-Disposition': 'attachment; filename="repair-experience.md"'})


def refresh_experience_document():
    from .repair_memory import export_local
    try:
        export_local(store)
    except OSError:
        pass


@app.post('/api/experiences/{id}/validate')
def validate_experience(id: str, body: ExperienceAction):
    from .experience import validate_and_activate
    try:
        result = validate_and_activate(store, id, body.expected_revision)
    except ValueError as error:
        raise HTTPException(409, str(error)) from None
    refresh_experience_document()
    return result


@app.post('/api/experiences/{id}/disable')
def disable_experience(id: str, body: ExperienceAction):
    from .experience import set_status
    try:
        result = set_status(store, id, body.expected_revision, 'disabled')
    except ValueError as error:
        raise HTTPException(409, str(error)) from None
    refresh_experience_document()
    return result


class KnowledgeEntry(BaseModel):
    province:str=Field(min_length=1,max_length=80,pattern=r'^[^\r\n|#]+$')
    city:str=Field(min_length=1,max_length=80,pattern=r'^[^\r\n|#]+$')
    intro:str=Field(min_length=1,max_length=10000)
    aliases:list[str]=Field(default_factory=list,max_length=30)
    tags:list[str]=Field(default_factory=list,max_length=12)
    practical:str=Field(default='',max_length=2000)

def knowledge_record(body):
    province,city,intro=body.province.strip(),body.city.strip(),body.intro.strip()
    if not all((province,city,intro)):raise HTTPException(422,'省份、城市和介绍不能为空')
    from .knowledge import records_from_text
    aliases=records_from_text(f'## {province}\n{city}|介绍')[0]['aliases']
    return dict(id=province+':'+city,province=province,city=city,intro=intro,aliases=sorted(set([*aliases,*(a.strip() for a in body.aliases if a.strip())])),
        tags=[tag.strip() for tag in body.tags if tag.strip()][:12],practical=body.practical.strip())

@app.get('/api/knowledge')
def knowledge(q:str='',province:str=''):
    from .knowledge import list_gaps,managed_records
    records=managed_records();query=q.strip().casefold()
    return dict(total=len(records),custom_count=sum(r['custom'] for r in records),provinces=sorted({r['province'] for r in records}),gaps=list_gaps(),
        records=[r for r in records if (not province or r['province']==province) and (not query or query in ' '.join([r['city'],r['province'],r['intro'],r.get('practical',''),*r['aliases'],*r.get('tags',[])]).casefold())])

@app.get('/api/knowledge/retrieve')
def knowledge_retrieve(q:str=''):
    from .knowledge import retrieve
    return {'records':retrieve(q.strip()) if q.strip() else []}

@app.post('/api/knowledge/records')
def add_knowledge(body:KnowledgeEntry):
    from .knowledge import managed_records,save_record
    record=knowledge_record(body)
    if any(r['id']==record['id'] for r in managed_records()):raise HTTPException(409,'这个城市已有资料，请打开原条目编辑')
    return save_record(record)

@app.put('/api/knowledge/records/{id:path}')
def update_knowledge(id:str,body:KnowledgeEntry):
    from .knowledge import managed_records,save_record
    record=knowledge_record(body)
    if id!=record['id']:raise HTTPException(422,'编辑时请保持原省份和城市名称')
    if not any(r['id']==id for r in managed_records()):raise HTTPException(404,'资料不存在')
    return save_record(record)

@app.delete('/api/knowledge/records/{id:path}')
def remove_knowledge(id:str):
    from .knowledge import managed_records,save_record
    if not any(r['id']==id for r in managed_records()):raise HTTPException(404,'资料不存在')
    save_record({'id':id,'deleted':True});return {'ok':True}

@app.get('/api/settings')
def settings_info():
    from urllib.parse import urlparse
    return dict(model_configured=health()['model_configured'],model_name=os.getenv('MODEL_NAME',''),
        provider_host=urlparse(os.getenv('MODEL_BASE_URL','')).hostname or '',
        weather_alerts_configured=bool(os.getenv('QWEATHER_API_HOST') and (os.getenv('QWEATHER_API_KEY') or os.getenv('QWEATHER_JWT'))))

from .platform import AgentSpec,WorkflowSpec,RuntimeSettings,VERIFICATION_AGENTS,seed as platform_seed,publish as platform_publish,snapshot as platform_snapshot,validate_workflows

def platform_body(kind,body):
    if kind=='agent':
        current = next((agent for agent in store.list('platform_agents') if agent['id'] == body.id), None)
        current_role = current['role'] if current else None
        if body.role != current_role and (body.role in VERIFICATION_AGENTS or current_role in VERIFICATION_AGENTS):
            raise HTTPException(422, '校验与复核成员由系统注册，角色固定')
        known={t['id'] for t in store.list('tools')}
        if not set(body.tool_ids)<=known:raise HTTPException(422,'绑定的工具服务不存在')
    else:
        all_flows=[w for w in store.list('platform_workflows') if w['id']!=body.id]+[body.model_dump()]
        try:
            for flow in all_flows:validate_workflows(flow,all_flows)
        except ValueError as exc:raise HTTPException(422,str(exc)) from None

async def platform_save(kind,body,expected):
    async with lock('platform-config'):
        platform_seed(store);platform_body(kind,body)
        try:return platform_publish(store,kind,body.model_dump(),expected)
        except ValueError:raise HTTPException(409,'配置已被更新，请刷新后再保存') from None

@app.get('/api/platform')
def platform_state():
    platform_seed(store)
    return dict(agents=store.list('platform_agents'),workflows=store.list('platform_workflows'),settings=store.get('platform_settings','runtime'),runtime=registry.pool.status())

@app.post('/api/platform/agents')
async def platform_register_agent(body:AgentSpec):return await platform_save('agent',body,None)

@app.put('/api/platform/agents/{id}')
async def platform_update_agent(id:str,body:AgentSpec,expected_version:int):
    if body.id!=id:raise HTTPException(422,'ID不能修改')
    return await platform_save('agent',body,expected_version)

@app.post('/api/platform/workflows')
async def platform_add_workflow(body:WorkflowSpec):return await platform_save('workflow',body,None)

@app.put('/api/platform/workflows/{id}')
async def platform_update_workflow(id:str,body:WorkflowSpec,expected_version:int):
    if body.id!=id:raise HTTPException(422,'ID不能修改')
    return await platform_save('workflow',body,expected_version)

@app.get('/api/platform/versions/{kind}/{id}')
def platform_versions(kind:Literal['agent','workflow'],id:str):
    return sorted([r for r in store.list('platform_'+kind+'_versions') if r['definition_id']==id],key=lambda r:-r['version'])

class RestoreVersion(BaseModel):
    version:int=Field(ge=1)
    expected_version:int=Field(ge=1)

@app.post('/api/platform/restore/{kind}/{id}')
async def platform_restore(kind:Literal['agent','workflow'],id:str,body:RestoreVersion):
    old=store.get('platform_'+kind+'_versions',id+':'+str(body.version))
    fields=AgentSpec if kind=='agent' else WorkflowSpec
    data={k:v for k,v in old.items() if k in fields.model_fields};data['id']=id
    return await platform_save(kind,fields.model_validate(data),body.expected_version)

@app.put('/api/platform/settings')
async def platform_settings(body:RuntimeSettings,expected_version:int):
    async with lock('platform-config'):
        platform_seed(store);old=store.get('platform_settings','runtime')
        if old['version']!=expected_version:raise HTTPException(409,'设置已更新，请刷新')
        if not any(w['id']==body.workflow_id for w in store.list('platform_workflows')):raise HTTPException(422,'选择的工作流不存在')
        record=dict(id='runtime',version=old['version']+1,**body.model_dump())
        store.put('platform_settings',record);return record

@app.post('/api/platform/workflows/{id}/preview')
def platform_preview(id:str,body:Requirements):
    from .platform import compile_workflow
    from .rental import attach_task as attach_rental_task
    platform_seed(store);workflow=store.get('platform_workflows',id)
    try:tasks=compile_workflow(workflow,store.list('platform_workflows'),body)
    except ValueError as exc:raise HTTPException(422,str(exc)) from None
    tasks=attach_rental_task(tasks,body)
    return dict(workflow_version=workflow['version'],runtime_conditions=any(t.guards for t in tasks),tasks=[t.model_dump(exclude={'platform_snapshot'}) for t in tasks])

if Path('dist').exists(): app.mount('/',StaticFiles(directory='dist',html=True),name='frontend')
