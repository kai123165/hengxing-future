"""Conversation memory and explicit planning gates, independent of form completeness."""
from .contracts import RequirementsDraft
from .short_term_memory import window

LABELS={'origin':'出发地','destination':'目的地','departure':'出发日期','returning':'返程日期','people':'出行人数','rooms':'住宿房间数','budget_cents':'全程总预算','preferences':'旅行偏好','hard_constraints':'必须遵守的条件'}

def trip_memory(session):
    draft=session.get('requirements_draft')
    source=draft if draft is not None else session.get('requirements') or {}
    return {k:v for k,v in source.items() if k in RequirementsDraft.model_fields and v is not None}

def history(session):
    return window(session)[0]

def context(session,run=None,plan=None):
    question=(run or {}).get('question')
    failure=(run or {}).get('failure')
    if not question and not failure:
        question=next((m['question'] for m in reversed(session.get('messages',[])) if m.get('kind')=='negotiation' and m.get('question')),None)
    conflict={k:question[k] for k in ('kind','text','groups','conflicts','actions') if k in question} if question else None
    if not conflict and failure:
        conflict={'kind':'failure','text':failure['message']}
    return dict(short_term_memory=window(session)[1],trip_details=trip_memory(session),confirmed_requirements=session.get('confirmed_requirements') or (session.get('requirements') if (session.get('requirements') or {}).get('confirmed') else None),
        validation_conflict=conflict,
        trip_focus=bool(session.get('trip_focus')),pending_question=session.get('pending_question') if session.get('trip_focus') else None,
        active_run={k:run[k] for k in ('status','simple','query','requirements') if k in run} if run else None,
        current_plan={k:plan[k] for k in ('summary','base','costs','unknowns','transport') if k in plan} if plan else None)

def memory_view(session):
    return dict(**window(session)[1],trip_details=trip_memory(session))

def planning_requested(result,session,text):
    if result is None or result.intent not in ('trip_planning','trip_change','trip_resume'):return False
    if not result.planning_evidence.strip() or result.planning_evidence.strip() not in text:return False
    if result.planning_action=='start':return result.intent=='trip_planning'
    if result.planning_action=='resume':return result.intent in ('trip_resume','trip_planning') and bool(trip_memory(session))
    if result.planning_action!='update' or result.intent!='trip_change' or not trip_memory(session):return False
    old=trip_memory(session)
    from .intake import requirement_updates
    changes=requirement_updates(result,old)
    return any(old.get(k)!=v for k,v in changes.items()) or any(k in old for k in result.clear_fields)

def recall_reply(session,fields):
    known=trip_memory(session);lines=[]
    for key in dict.fromkeys(fields):
        value=known.get(key)
        if value is None:lines.append(f'{LABELS[key]}还没有确定')
        else:
            display=f'{value/100:g} 元（所有人合计）' if key=='budget_cents' else '、'.join(value) if isinstance(value,list) else str(value)
            lines.append(f'{LABELS[key]}是 {display or "暂未指定"}')
    return '你在这段对话中记录的'+ '；'.join(lines)+'。'

def attach_trip_card(store,session_id,text,kind):
    m=store.message(session_id,'assistant',text,kind=kind)
    s=store.get('sessions',session_id)
    s['trip_card']={'message_id':m['id']};s['trip_focus']=True
    store.put('sessions',s)

RUN_LABELS={'created':'已接收需求','planning':'正在安排查询','executing':'正在查询交通、住宿等信息','synthesizing':'正在整理路书','repairing':'正在调整不满足条件的安排','validating':'正在核对预算和时间','rendering':'正在生成路书','paused':'已暂停后续查询','completed':'已完成','waiting_user':'正在等待你确认调整','cancelled':'已取消','failed':'本次未完成'}

def status_reply(run):
    return '当前'+RUN_LABELS.get(run['status'],'正在处理')+'。' if run else '这段对话目前没有正在执行的规划或查询。'
