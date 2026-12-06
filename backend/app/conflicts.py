"""Explain failed validation using the actual plan; never infer budget from failure alone."""
import re
from datetime import datetime,timedelta,timezone

CATEGORIES={'weather':'天气风险','schedule':'时间安排','traffic':'交通与车次','calculation':'费用计算','budget':'预算不足','system':'方案校验'}
SUGGESTIONS={'weather':'调整日期、目的地或替换受影响活动。','schedule':'由小序继续尝试其他交通方式、就近活动与更精简的动线，保留原日期和预算；无需为排程错误修改需求。',
    'traffic':'重新核对实际班次并围绕乘车时刻重排；需要时再调整日期或起终点。','calculation':'重新核算费用口径和数量，保留已确认的预算。',
    'budget':'可保留预算重新压缩方案，或明确提高预算后再核验。','system':'按原条件重新生成并校验，用户无需为方案生成错误放宽条件。'}

def category(code):
    if code.startswith('WEATHER_'):return 'weather'
    if code=='BUDGET_EXCEEDED':return 'budget'
    if code in ('DUPLICATE_COST','COST_QUANTITY'):return 'calculation'
    if code.startswith('RAIL_') or code=='DRIVING_SINGLE_LEG_TOO_LONG':return 'traffic'
    if code.startswith('DRIVING_'):return 'system'
    if code in ('TIME_OVERLAP','TRANSFER_BUFFER_SHORT','ACTIVITY_DATE','DAY_MISSING') or code.startswith('SCHEDULE_'):return 'schedule'
    return 'system'

def as_dict(value):return value.model_dump(mode='json') if hasattr(value,'model_dump') else value or {}
def dt(value):
    try:
        parsed=datetime.fromisoformat(str(value))
        return parsed.astimezone(timezone(timedelta(hours=8))) if parsed.utcoffset() is not None else parsed
    except (ValueError,TypeError):return None
def describe_activity(a):
    start,end=dt(a.get('start')),dt(a.get('end'))
    return (start.strftime('%m-%d %H:%M')+('—'+end.strftime('%m-%d %H:%M' if end.date()!=start.date() else '%H:%M') if end else '')+' ' if start else '')+'「'+a.get('title','未命名活动')+'」'

def explain_issue(issue,plan,req,report):
    code=issue.get('code','');detail=str(issue.get('detail',''))
    activities=plan.get('activities',[]);costs=plan.get('costs',[])
    if code=='SCHEDULE_INFEASIBLE':
        fixed=[a for a in activities if a.get('rail_segment_id') or a.get('driving_journey_id') or a.get('fixed_time')]
        names='、'.join('「'+a.get('title','固定安排')+'」' for a in fixed[:3])
        return '当前主要行程与固定时间无法衔接'+('，涉及'+names if names else '')+'。需要重新选择路线或调整可选游览，再核对交通与预约。'
    if code=='SCHEDULE_SEARCH_LIMIT':
        return '本轮尚未算出可衔接的主线安排，需要继续搜索或减少可选点位。'
    activity=next((a for a in activities if a.get('id')==detail or detail.startswith(str(a.get('id'))+' ')),None)
    if code=='BUDGET_EXCEEDED':
        total=report.get('total_cents',0);budget=req.get('budget_cents',0)
        search=report.get('budget_search') or {}
        if search.get('searched') and search.get('rail_cents',0)>budget:
            premium=[]
            for journey in plan.get('rail_journeys',[]):
                if not journey.get('recommended'):continue
                for leg in journey['segments']:
                    if leg.get('suggested_seat') in ('商务座','特等座','一等座'):
                        premium.append(leg['train_code']+' '+leg['from_station']+'→'+leg['to_station']+'的'+leg['suggested_seat'])
            reason=f'已补查经济班次和可衔接的中转组合，目前查到的可用往返车票仍需 ¥{search["rail_cents"]/100:.2f}（{req.get("people")}人合计），单是车票就比全程预算 ¥{budget/100:.2f} 高 ¥{(search["rail_cents"]-budget)/100:.2f}。'
            if premium:reason+='其中包含'+ '、'.join(premium)+'；较低席别没有满足本次人数的已确认余票。'
            if search.get('unknown'):reason+='住宿、餐饮等尚有待核实费用，不能把车票小计当成全程总价。'
            return reason+'这是已查候选范围内的结果，不能据此认定所有渠道都没有更便宜的方案。'
        if any(i.get('status')=='fail' and i.get('code') in ('COST_QUANTITY','DUPLICATE_COST','CONSTRAINT_CHANGED','REPAIR_COST_REMOVED','REPAIR_PRICE_UNKNOWN','REPAIR_PRICE_UNSUPPORTED') for i in report.get('issues',[])):
            return f'当前列出的费用合计 ¥{total/100:.2f}，但费用口径或条件还未核对正确，需要先重新核算，暂不能据此要求提高预算。'
        estimated=any(c.get('reliability')!='real' for c in costs if c.get('unit_cents') is not None)
        return f'当前方案已列费用合计 ¥{total/100:.2f}'+('（含估算）' if estimated else '')+f'，本次总预算 ¥{budget/100:.2f}，超出 ¥{max(0,total-budget)/100:.2f}。'
    if code in ('TIME_OVERLAP','TRANSFER_BUFFER_SHORT') and activity:
        ordered=sorted(activities,key=lambda a:a.get('start',''));index=next(i for i,a in enumerate(ordered) if a is activity)
        if index:
            before=ordered[index-1];end,start=dt(before.get('end')),dt(activity.get('start'))
            if end and start and end.utcoffset() is not None and start.utcoffset() is not None:
                gap=(start-end).total_seconds()/60
                if code=='TIME_OVERLAP':return describe_activity(before)+'与'+describe_activity(activity)+f'重叠了 {-gap:g} 分钟。'
                transfer=activity.get('transfer_minutes') or 0;buffer=activity.get('buffer_minutes') or 0
                from .contracts import Activity
                from .timing import fixed,required_before
                parsed=Activity.model_validate(activity)
                if not fixed(parsed):
                    required=required_before(Activity.model_validate(before),parsed)
                    duration=(parsed.end-parsed.start).total_seconds()/60
                    return describe_activity(activity)+f'的参考时段共 {duration:g} 分钟（已包含短途接驳），但接驳约需 {transfer} 分钟，另留缓冲 {buffer} 分钟；结合前项衔接仍缺少 {max(0,required-gap):g} 分钟，需要减少游览或更换地点/交通方式。'
                return describe_activity(before)+'结束后，到'+describe_activity(activity)+f'只有 {gap:g} 分钟；接驳约需 {transfer} 分钟，另需缓冲 {buffer} 分钟，缺少 {max(0,transfer+buffer-gap):g} 分钟。'
    if code=='ACTIVITY_DATE' and activity:
        return describe_activity(activity)+f'的起止时间有误或超出了已确认的 {req.get("departure")} 至 {req.get("returning")} 行程范围。'
    if code=='DAY_MISSING':
        first,last=dt(req.get('departure')),dt(req.get('returning'))
        covered={str(a.get('start',''))[:10] for a in activities}
        missing=[(first+timedelta(days=i)).strftime('%Y-%m-%d') for i in range((last-first).days+1) if (first+timedelta(days=i)).strftime('%Y-%m-%d') not in covered] if first and last else []
        return '以下日期没有安排完整日程：'+'、'.join(missing)+'。' if missing else '每日安排没有覆盖全部已确认的出行日期。'
    if code=='DUPLICATE_COST':
        cost=next((c for c in costs if c.get('id')==detail),{})
        return '「'+cost.get('label','费用项目')+'」被重复计费，需要先去重核算。'
    if code=='COST_QUANTITY':return detail+'；这是方案的费用数量错误，应重新核算。'
    if code=='TIMEZONE_MISSING':return (describe_activity(activity) if activity else '某项活动')+'没有标明时区，无法可靠核对先后顺序。'
    if code=='DRIVING_SINGLE_LEG_TOO_LONG':
        return detail+'。为安全起见，建议增加行程天数，或明确确认在途中城市停留休息后再继续；不会把这段驾驶强行塞进一天。'
    if code in ('RAIL_SEGMENT_UNKNOWN','RAIL_SEGMENT_DUPLICATE'):
        return (describe_activity(activity) if activity else '列车活动')+('引用了本次查询中不存在的车段。' if code=='RAIL_SEGMENT_UNKNOWN' else '重复安排了同一真实车段。')
    if code=='CONSTRAINT_CHANGED':return '生成方案使用的日期、人数、房间、预算或需求版本与已确认条件不一致，需要按原条件重新生成。'
    if code=='ACTIVITIES_MISSING':return '方案尚未生成可执行的每日活动安排。'
    # Replace internal references with the corresponding activity/cost name.
    for a in sorted(activities,key=lambda a:len(str(a.get('id',''))),reverse=True):
        ref=str(a.get('id',''))
        if ref:detail=re.sub(r'(?<![\w-])'+re.escape(ref)+r'(?![\w-])',lambda _:describe_activity(a),detail)
    for c in costs:
        ref=str(c.get('id',''))
        if ref:detail=re.sub(r'(?<![\w-])'+re.escape(ref)+r'(?![\w-])',lambda _:'「'+c.get('label','费用项目')+'」',detail)
    detail=re.sub(r'；添加 rail_segment_id=\S+ 的列车活动','；需要把实际车次列入当日日程',detail)
    if not re.search('[\u4e00-\u9fff]',detail):
        return {'EVIDENCE_MISSING':'有活动或费用引用了本次查询中不存在的证据，需重新核对来源。','TIMEZONE_MISSING':'活动时间没有标明时区，无法可靠核对先后顺序。','RAIL_SEGMENT_UNKNOWN':'列车活动引用了本次查询中不存在的车段。','RAIL_SEGMENT_DUPLICATE':'同一真实车段被重复安排。'}.get(code,'该项方案校验没有通过，需按原条件重新核对。')
    return detail

def build_question(report,plan,req,repairs=3,business_only=False):
    plan,req=as_dict(plan),as_dict(req)
    conflicts=[];seen=set()
    for issue in report.get('issues',[]):
        if issue.get('status')!='fail':continue
        group=category(issue.get('code',''));reason=explain_issue(issue,plan,req,report)
        if business_only and group not in ('budget','weather'):continue
        if business_only and group=='budget' and any(i.get('status')=='fail' and i.get('code') in ('COST_QUANTITY','DUPLICATE_COST','CONSTRAINT_CHANGED','REPAIR_COST_REMOVED','REPAIR_PRICE_UNKNOWN','REPAIR_PRICE_UNSUPPORTED') for i in report.get('issues',[])):continue
        if (group,reason) in seen:continue
        seen.add((group,reason));conflicts.append({'category':group,'code':issue.get('code'),'reason':reason,'suggestion':SUGGESTIONS[group]})
    groups=[{'category':key,'title':CATEGORIES[key],'suggestion':SUGGESTIONS[key],'items':[c for c in conflicts if c['category']==key]} for key in CATEGORIES if any(c['category']==key for c in conflicts)]
    kinds={g['category'] for g in groups}
    kind=next(iter(kinds)) if len(kinds)==1 else 'mixed' if kinds else 'system'
    allow_budget='budget' in kinds and not kinds & {'weather','calculation','system'}
    if kinds & {'calculation','system'}:
        for group in groups:
            if group['category']=='budget':group.update(title='预算待核算',suggestion='先修正方案和费用计算，再判断是否确实超出预算。')
    extreme=any(c['code']=='WEATHER_EXTREME_ALERT' for c in conflicts)
    long_drive=any(c['code']=='DRIVING_SINGLE_LEG_TOO_LONG' for c in conflicts)
    if long_drive:
        for group in groups:
            if group['category']=='traffic':group.update(title='单程驾驶过长',suggestion='建议增加行程天数；若途中停留，请补充经停城市与住宿安排后重排。')
    retry_labels={'budget':'保留预算，压缩方案','calculation':'按原条件重新核算','schedule':'按原日期重排时间','traffic':'重新查询车次并安排接驳','system':'按原条件重新生成','weather':'保留日期，调整活动','mixed':'保留条件，逐项修复'}
    actions=[] if extreme or long_drive else [{'id':'retry','label':retry_labels[kind]}]
    if allow_budget:actions.append({'id':'adjust_budget','label':'调整预算并重新核验'})
    edit_labels={'schedule':'调整行程天数或日期','traffic':'调整日期或起终点','budget':'调整住宿或行程'}
    if kinds & {'weather','traffic'} or allow_budget:actions.append({'id':'edit_requirements','label':edit_labels.get(kind,'调整日期或行程')})
    actions.append({'id':'decline','label':'暂不生成路书'})
    headline='这次没有生成路书，仍有以下问题：' if conflicts else '这次没有取得完整的校验结果，需要按原条件重新核对。'
    text=headline+'\n\n'+'\n'.join(f'{i+1}. {c["reason"]}' for i,c in enumerate(conflicts[:12]))
    if len(conflicts)>12:text+=f'\n另有 {len(conflicts)-12} 项，可展开冲突详情查看。'
    text+='\n\n'+ '\n'.join(g['title']+'：'+g['suggestion'] for g in groups)
    if conflicts:text+='\n\n原出行条件已保留。'+('当前仍未核验出可执行的安排，不需要你为排程问题放宽条件。' if kinds=={'schedule'} else '涉及出行条件的修改仍需你确认。')
    return dict(explanation_version=3,requires_user=bool(kinds & {'budget','weather'}) or long_drive,kind=kind,groups=groups,conflicts=conflicts,actions=actions,can_adjust_budget=allow_budget,
        text=text,diagnostic=report,repairs=repairs,minimum_cents=report.get('total_cents',0),planned_total_cents=report.get('total_cents',0),budget_cents=req.get('budget_cents'))

def latest_plan(store,run_id):
    run=store.get('runs',run_id)
    if selected:=run.get('selected_plan_id'):
        try:
            record=store.get('plans',selected)
            if record['run_id']==run_id:return record
        except KeyError:
            pass
    with store.lock:
        row=store.db.execute("SELECT data FROM records WHERE kind='plans' AND json_extract(data,'$.run_id')=? ORDER BY CAST(json_extract(data,'$.plan.version') AS INTEGER) DESC LIMIT 1",(run_id,)).fetchone()
    if not row:return None
    import json
    return json.loads(row[0])

def public_question(store,run):
    question=run.get('question')
    if not question:return None
    if question.get('explanation_version')==3:return question
    record=latest_plan(store,run['id'])
    report=question.get('diagnostic') or (record or {}).get('validation') or {}
    return {**question,**build_question(report,(record or {}).get('plan'),run.get('requirements'),question.get('repairs',3))}

def last_conflict_run(store,session,active=None):
    if active and (active.get('question') or (active.get('failure') or {}).get('message')):
        return active
    for message in reversed(session.get('messages',[])):
        if message.get('kind') in ('negotiation','run_failure') and message.get('run_id'):
            try:run=store.get('runs',message['run_id'])
            except KeyError:continue
            if run.get('question') or (run.get('failure') or {}).get('message'):
                return run
    return None

def conflict_reply(store,run):
    if run is None:return None
    question=public_question(store,run)
    return question['text'] if question else run['failure']['message']

def is_conflict_followup(text):
    if len(text)>100 or re.search('改成|改为|修改|调整|增加|减少|降低|提高|改到|换成|改期|重新安排|重排|重试|取消|继续规划',text):return False
    return bool(re.search(r'(哪里|哪儿|哪一项|哪项|哪些|哪个地方).{0,16}(冲突|问题|不对|错误|失败|没通过)|(为什么|什么原因).{0,14}(冲突|失败|不通过|没通过)|冲突.{0,8}(原因|在哪)|具体.{0,8}(原因|错误|冲突)',text))

def session_view(store,session):
    messages=[];cache={}
    for original in session.get('messages',[]):
        m=original
        if m.get('kind')=='negotiation' and m.get('run_id'):
            run_id=m['run_id']
            if run_id not in cache:
                try:cache[run_id]=public_question(store,store.get('runs',run_id))
                except KeyError:cache[run_id]=None
            question=cache[run_id]
            if question:m={**m,'text':question['text'],'question':question}
        messages.append(m)
    return {**session,'messages':messages}
