import re
from datetime import datetime, timedelta, timezone
from pydantic import ValidationError
from .contracts import RequirementsDraft, Requirements, RouteDecision

FIELDS=('origin','destination','departure','returning','people','rooms','budget_cents')
LABELS={'origin':'出发地','destination':'目的地','transport_mode':'交通方式','departure':'出发日期','returning':'返程日期','people':'人数','rooms':'房间数','budget_cents':'总预算'}
PROVINCES=frozenset('河北 山西 辽宁 吉林 黑龙江 江苏 浙江 安徽 福建 江西 山东 河南 湖北 湖南 广东 海南 四川 贵州 云南 陕西 甘肃 青海 台湾'.split())
REGIONS={'内蒙古自治区':'内蒙古','广西壮族自治区':'广西','西藏自治区':'西藏','宁夏回族自治区':'宁夏','新疆维吾尔自治区':'新疆'}
RECOMMENDED_CITIES={'河北':'石家庄','山西':'太原','辽宁':'沈阳','吉林':'长春','黑龙江':'哈尔滨',
 '江苏':'南京','浙江':'杭州','安徽':'合肥','福建':'厦门','江西':'南昌','山东':'青岛',
 '河南':'郑州','湖北':'武汉','湖南':'长沙','广东':'广州','海南':'海口','四川':'成都',
 '贵州':'贵阳','云南':'昆明','陕西':'西安','甘肃':'兰州','青海':'西宁','台湾':'台北',
 '内蒙古':'呼和浩特','广西':'桂林','西藏':'拉萨','宁夏':'银川','新疆':'乌鲁木齐'}


def province_key(place):
    name=(place or '').strip()
    short=REGIONS.get(name,name.removesuffix('省'))
    return short if short in PROVINCES or short in REGIONS.values() else None


def province_recommendation(place):
    """A province can start planning on a concrete, rail-friendly city."""
    key=province_key(place)
    city=RECOMMENDED_CITIES.get(key) if key else None
    if not city:return None,''
    return city,f'「{place.strip()}」是省级区域，已按{city}自动安排（铁路通达、景点集中）；如需换城市可直接修改。'


def intent_clauses(text):
    return [part.strip() for part in re.split(r'[，,。；;！？\n]|但是|不过|但', text) if part.strip()]


def inferred_preferences(text):
    """Keep clearly stated preferences in the user's words when the router omits them."""
    pattern = r'不赶|不要(?:太)?赶|不(?:要|想|喜欢).{0,8}(?:拍照|夜游|打卡)|(?:想|希望|喜欢|优先).{0,16}(?:轻松|悠闲|拍|出片|夜游|好看|好玩|博物馆|步行少|充实|少折返)|多(?:安排|去|玩|逛|拍)|充实一点'
    return [part for part in intent_clauses(text) if re.search(pattern, part)][:6]


def preference_conflicts(text, preference):
    denial = r'不(?:想|要|喜欢|用|需要)|避免|拒绝|别'
    for topic in (r'拍照|摄影|出片', r'夜游|夜景', r'打卡'):
        mentions = [part for part in intent_clauses(text) if re.search(topic, part)]
        if (mentions and all(re.search(denial, part) for part in mentions)
                and re.search(topic, preference) and not re.search(denial, preference)):
            return True
    return False


def requirement_updates(result, existing):
    updates = result.requirements.model_dump(mode='json', exclude_none=True) if result.requirements else {}
    if result.planning_action == 'update':
        for field, removals in (
            ('preferences', result.remove_preferences), ('hard_constraints', result.remove_constraints),
        ):
            additions = updates.get(field) or []
            old = existing.get(field) or []
            removed = set(removals) & set(old)
            if additions or removed:
                updates[field] = list(dict.fromkeys([*(item for item in old if item not in removed), *additions]))
            else:
                updates.pop(field, None)
    return updates


def trip_location_issue(origin, destination):
    for field, place in (('origin',origin),('destination',destination)):
        if not place:
            continue
        name=place.strip()
        short_name=REGIONS.get(name,name.removesuffix('省'))
        if short_name in PROVINCES or short_name in REGIONS.values():
            example='，例如昆明、大理或丽江' if short_name=='云南' else ''
            return f'「{name}」是省级地区，请填写具体的{LABELS[field]}城市或车站{example}。'
    return None

def merge_inferred(decision,text):
    extra=inferred_preferences(text)
    if decision.intent not in ('trip_planning','trip_change') or not decision.requirements:return decision
    current=list(decision.requirements.preferences or [])
    merged=list(dict.fromkeys([*(item for item in current if not preference_conflicts(text, item)),*extra]))
    if merged==current:return decision
    payload=decision.requirements.model_dump(exclude_none=True)
    payload['preferences']=merged
    decision.requirements=RequirementsDraft.model_validate(payload)
    return decision


async def interpret(model,session,text,today,run=None,plan=None):
    instruction=(
        '你是语义意图Router，只决定本轮是否需要工具或进入旅行流程。默认是chat，由正常云端对话回答，不是旅行表单机器人。'
        '结合本会话原始历史和memory判断用户这轮的言语行为，区分提问、回顾、聊天、明确计划旅行和修改条件。不要只看地名、金额、日期或旧草稿是否存在。'
        'messages只包含当前会话短期窗口，memory.short_term_memory说明是否已裁剪或清空；没有提供的旧聊天不能自行补全。已保存出行条件仍以memory.trip_details为准。'
        '只有本轮明确要求或表达要实际旅行/规划时：intent=trip_planning，planning_action=start，planning_evidence为本轮原文中能证明该意图的逐字引用；信息不全仍可start，requirements只含有根据的已知信息。'
        '例“我想去青岛玩”“帮我规划三天青岛旅游”可以start；“青岛属于哪个省”“解释一下旅游预算”“预算是什么意思”“我想去买菜”“去青岛怎么坐车”只是普通问题，不能start。'
        '只有已存在旅行上下文，且本轮明确提供或修改条件时：intent=trip_change，planning_action=update，并逐字引用本轮表达修改/补充的planning_evidence。'
        '短回复如“两人”“22号回来”“3000元”仅在trip_focus=true且正在回答相应出行条件问题时作增量update；脱离该语境应chat或needs_clarification，只轻量澄清，不能触发行程卡。'
        '明确“继续刚才的旅行规划”使用trip_resume、planning_action=resume，原文作为planning_evidence。用户只是说“刚才我说的”“我问的是之前的”不是继续规划。'
        '“刚才我的预算是多少”“之前说几个人去”“我定的哪天出发”使用trip_question、planning_action=none、requirements=null；recall_fields填对应需要回顾的已保存字段，如budget_cents、people、departure。'
        '询问实际花费/推荐价格不等于询问用户的预算，不混用。泛指追问可以trip_question但recall_fields为空，由正常对话结合历史回答。'
        '用户追问“哪里冲突了”“为什么没通过”“具体什么错误”“为什么一直协商”时使用conflict_question，不是trip_question预算回顾，不填写recall_fields，不启动或修改行程。结合memory.validation_conflict中的实际失败项解释。'
        '普通知识、数学、翻译、写作、编程、闲聊、旅行知识问答及不清楚含义的输入，使用chat或needs_clarification，planning_action=none、requirements=null；不能以不认识或超范围为由启动旅行。'
        '取消/停止规划或不想旅游使用cancel_planning；纯进度询问使用run_status_query，聊天不是修改在途行程。'
        '实时查询天气、车次余票票价/经停、路线、酒店地点、景点、餐饮地点，使用simple_query，query.requests为请求列表。'
        '每项{capability:traffic/weather/hotel/spots/food,question:独立可理解的中文查询问题}。同一句车次加天气要拆成两项，不漏项；同领域不同城市也可拆开。'
        'question补全当前会话中明确的指代、城市、方向、日期、车次和偏好，相对日期按today换算；只沿用本会话最新适用条件，不猜未知字段。'
        '例如“明天保定去青岛的车次和青岛天气”拆为traffic与weather；“G101沿途停哪些站”只有traffic，不要求往返日期。'
        '凡是独立查车票、车次、余票或票价（包括车次加天气），都使用simple_query并填写query_form，先让用户在查询卡确认。'
        'query_form包含origin、destination、date、people、include_weather；根据用户本轮及明确适用的会话上下文预填，未知城市和日期为null，不猜出发地。人数未提及时为1。'
        '如“查青岛的车次”：destination=青岛，origin=null，date=null；“明天去北京的车次”：destination=北京，date按today换算。'
        '组合请求仍保留query.requests中全部所需查询，include_weather说明是否同时查目的地天气。query_clarification为空，缺字段由查询卡收集。'
        '只询问某个车次经停站或市内路线时，不填query_form，直接按专项查询处理。其他查询缺必要条件才用query_clarification。'
        '地点搜索、独立查询都不需要人数、房间、预算，不启动旅行表单，不强制生成路书；不能把查询车次误当旅行规划。'
        '普通静态知识问答仍用chat；需要尚未接入的数据时坦诚说明能力边界，不编造实时结果。'
        '完整路书支持中国各地的2—14天旅行。不论城市、区县还是景区，destination 都保留用户明确说的地点原名和省市限定，不擅自替换成上级城市；系统会核实归属。'
        '用户直接给省级地区（如“河南”“云南”）作目的地时仍按旅行规划处理，destination 保留省级原名即可，系统会自动推荐代表性城市并说明，不要反复要求用户先给城市。'
        '如“我想去九寨沟玩”应识别为旅行规划，destination=九寨沟；如果正在确认目的地，用户只回复“九寨沟”或补充“就是四川阿坝那个”，应作目的地增量更新并保留原地点名。不要把普通知识提问当成旅行规划。'
        '新建旅行可以沿用历史中用户主动表达且适用的约束；修改现有条件只返回本轮明确增量。旧助手示例和未保存的默认卡片不是用户确认的信息。'
        '大学生、情侣、带父母等只交代背景，不推定喜欢打卡、体力、节奏或消费。保留否定的对象和作用范围，不能把“不想拍照”提取成“喜欢拍照”。'
        '修改偏好或限制时，requirements只写新增项。撤销或替换指定旧偏好/限制时，在remove_preferences或remove_constraints逐字复制memory.trip_details中应移除的旧条目，保留其他条目。'
        'requirement_evidence以字段名或偏好、限制原文为键，以本轮原话里的逐字片段为值。只记录有原文依据的项目。'
        'understanding只用于向用户解释“这句模糊的话我准备怎么安排”，不是表单字段，最多4条，每条含kind、topic、basis、reading、effect、confidence。'
        'kind=explicit时basis必须是本轮逐字原话；kind=inferred时basis引用本轮的身份或背景词（如“大学生”“闺蜜”）。reading写你理解到的需求，effect写具体会怎么落实，不要重复已确认的日期、人数、预算、目的地。'
        '身份词（大学生、情侣、带父母等）只能作为inferred假设展示，不能写成事实，也不能因此修改requirements、节奏、人数预算或限制。欲望词（多拍照、多安排、出片、轻松、不赶）可以是explicit，并在effect中说明会多排景点、留拍照时间或放慢节奏。'
        '轻松、出片是软偏好，不自行发明景点数量、步行上限或预算。若同一轮要求确实互斥，或者省级诉求如看雪山会明显改变默认城市却无法确定具体目的地，'
        '用needs_clarification、planning_action=none、planning_evidence引用本轮原话，trip_clarification只问一个关键问题。缺一般字段仍走原需求收集。'
        '字段缺失为null，不猜人数、房间、预算、日期。用户明确说某条件未定时放clear_fields；金额为整数分，日期YYYY-MM-DD，相对日期按北京时间today。'
        'transport_mode只在用户明确表达时填写：自驾、开车、驾车、自己开车去为driving；明确坐火车、高铁、铁路或公共交通为rail；没有明确表达则为null，沿用已保存值，新行程默认rail。用户说“不坐高铁，开车去”应更新为driving。'
        'rental_car是独立于城际交通的用车条件。“坐高铁到洛阳再租车”填transport_mode=rail且rental_car=true；“在出发地租车一路开去”填driving且rental_car=true。明确需要租车或已租车填true，明确不租、开自己车或明确改为全程打车填false。普通未提及留null。'
        '只说“到当地自驾”且上下文没有说明车从哪来时，用needs_clarification，引用原话并只问“到当地租车，还是已经有车？”。用户回答时使用本轮逐字回答作为planning_evidence；已有草稿就更新，没有草稿则用trip_planning/start并从上文保留用户已给的出行条件。对已确认的取还车地点、时间，原样保留在hard_constraints，租车不代表已预订。'
        '预算明确不得超过、最多或严格上限时，budget_policy=strict；大约、参考预算时为reference，未表达时为null。偏好与hard_constraints保留用户原话，明确的步行分钟上限、必去地点与固定预约不能省略。不要从老人同行自行推断行动限制。'
        '任何非规划提问都不得输出planning_action=start/update/resume。needs_clarification仅指澄清消息意思，不授予启动表单的权限。'
        '返回严格符合schema的JSON：'+str(RouteDecision.model_json_schema())
    )
    from .conversation import context,history
    data=dict(today=today,timezone='Asia/Shanghai',latest_message=text,memory=context(session,run,plan),messages=history(session))
    for attempt in range(2):
        try:
            raw=await model.json(instruction,data)
            decision = RouteDecision.model_validate(raw)
            if decision.intent == 'trip_change' and decision.planning_action == 'update':
                old_preferences = data['memory']['trip_details'].get('preferences') or []
                contradicted = [item for item in old_preferences if preference_conflicts(text, item)]
                decision.remove_preferences = list(dict.fromkeys([*decision.remove_preferences, *contradicted]))
            return merge_inferred(decision,text)
        except ValidationError as error:
            if attempt: return None
            data['format_errors']=[{'field':'.'.join(map(str,e['loc'])),'type':e['type']} for e in error.errors(include_input=False,include_url=False)]
            instruction+=' 上次输出字段格式不正确，请按 schema 修正；不能确定的可选字段用 null，不能猜测用户信息。'
        except RuntimeError as error:
            if str(error)!='MODEL_INVALID_JSON': raise
            if attempt:return None
            instruction+=' 上次没有返回有效 JSON 对象，请仅返回符合 schema 的 JSON。'
    return None


def collect(session,result,message_id,today,*,location=None,destination_issue=None,destination_override=None,destination_note=''):
    previous_version=session.get('requirement_version',(session.get('requirements') or {}).get('version',0))
    existing=session.get('requirements_draft') or session.get('requirements') or {}
    base={k:v for k,v in existing.items() if k in RequirementsDraft.model_fields and v is not None}
    if result.planning_action == 'start' and starts_new_destination(result, base):
        base = {}
        session['requirement_sources'] = {}
        session['intent_requirement_quotes'] = {}
    updates=requirement_updates(result, base)
    base.update(updates)
    for key in result.clear_fields:base.pop(key,None)
    if destination_override:base['destination']=destination_override
    draft=RequirementsDraft.model_validate(base)
    session['requirements_draft']=draft.model_dump(mode='json',exclude_none=True)
    sources=session.setdefault('requirement_sources',{})
    for key in updates:sources[key]=message_id
    for key in result.clear_fields:sources.pop(key,None)
    missing=[k for k in FIELDS if getattr(draft,k) is None]
    session['collecting_requirements']=True
    session['requirements']=None
    known=[]
    for key in FIELDS:
        value=getattr(draft,key)
        if value is not None:
            known.append(f'{LABELS[key]}：'+(f'{value/100:g} 元' if key=='budget_cents' else {'rail':'公共交通（铁路）','driving':'自驾'}.get(value,str(value))))
    prefix='已记录：'+'，'.join(known)+'。' if known else ''
    location_issue=trip_location_issue(draft.origin,draft.destination) or destination_issue
    if location_issue:
        session['pending_question']=location_issue
        return None,location_issue
    resolved=f'已定位「{location.name}」，位于{location.region}。' if location else ''
    resolved=destination_note+resolved
    if missing:
        question=resolved+prefix+'还需要确认：'+'、'.join(LABELS[k] for k in missing)+'。'
        session['pending_question']=question
        return None,question
    if not 1 <= (draft.returning-draft.departure).days <= 13:
        question='请调整出发或返程日期：支持 2—14 天行程，返程需晚于出发 1—13 天。'
        session['pending_question']=question
        return None,question
    if draft.departure<datetime.fromisoformat(today).date():
        question='你提供的出发日期已经过去，请确认新的出发日期和返程日期。'
        session['pending_question']=question
        return None,question
    session['requirement_version']=previous_version+1
    req=Requirements(**draft.model_dump(exclude_none=True),destination_location=location,version=session['requirement_version'],source_message_ids=list(dict.fromkeys(sources.values())),confirmed=False)
    session['requirements']=req.model_dump(mode='json')
    session['pending_question']=None
    session['collecting_requirements']=False
    return req,resolved+'出行条件已补全，请确认后开始规划。'


def starts_new_destination(result, existing):
    destination = result.requirements.destination if result.requirements else None
    return bool(destination and existing.get('destination') and
                destination not in (existing['destination'], province_recommendation(existing['destination'])[0])
                and province_recommendation(destination)[0] != existing['destination'])
