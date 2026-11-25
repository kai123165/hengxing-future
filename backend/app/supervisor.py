from .contracts import Plan, Task
from .errors import ExecutionError
from pydantic import ValidationError


def model_sources(evidence):
    """Keep full source snapshots in storage, omit map geometry from model context."""
    import json
    from .local_routes import route_minutes
    result=[]
    for e in evidence:
        values=e.get('values',{})
        if 'driving' in values:
            driving=values['driving']
            values={'driving':{**driving,'journeys':[{key:value for key,value in journey.items() if key!='polyline'}
                for journey in driving.get('journeys',[])]}}
        elif 'railway' in values:
            values={'railway':values['railway'],'errors':values.get('errors',[])}
        elif values.get('tool','').startswith('maps_direction_'):
            raw=values.get('result',{})
            payload=raw.get('structuredContent')
            if not isinstance(payload,dict):
                payload={}
                for block in raw.get('content',[]):
                    if block.get('type')!='text':continue
                    try:
                        candidate=json.loads(block.get('text',''))
                    except ValueError:
                        continue
                    if isinstance(candidate,dict):payload=candidate;break
            values={'tool':values['tool'],'arguments':values.get('arguments',{}),'route_minutes':route_minutes(payload)}
        result.append({**e,'values':values})
    return result

class Supervisor:
    def __init__(self, model): self.model=model
    async def query_dag(self, query):
        return [Task(task_id=f'{item.capability}_{i+1}',capability=item.capability,
            inputs={'kind':'service_query','question':item.question},requirement_version=query.version)
            for i,item in enumerate(query.requests)]
    async def dag(self, req):
        # These independent factual queries always apply to a complete itinerary.
        return [Task(task_id=domain,capability=domain,requirement_version=req.version) for domain in ('traffic','weather','hotel','spots','food')]
    async def plan(self, req, evidence, version, previous=None, diagnostic=None):
        from .railway import evidence_rail
        from .driving import evidence_driving
        from .journey_time import driving_skeleton
        journeys,rail_notes=evidence_rail(evidence)
        driving_journeys,driving_notes=evidence_driving(evidence)
        from .weather_risk import analyze
        weather=analyze(evidence,req)
        prompt=('你是旅行 Supervisor，依据证据合成或修复详细方案。'
            '确认需求、需求版本、方案版本由服务端管理，你不得修改；程序会注入这些权威字段。'
            '实际报价缺失时保留未知。采用预算预核所提供的来源范围；报价与有来源的估算区间须分别标明。不能为满足预算压低估价，不能编造房态或预约。'
            '缺证据的事实明确放入 unknowns，保留真实查询得到的地点、地址和天气；未知资源不等于整个计划不能写。'
            '费用必须区分单价和数量：单程车票、逐段车票、单次门票用person，数量为人数；只有单价确为每人每方向且同时覆盖往返时才用person_direction，数量为人数×2；不能对每一单程重复乘往返2方向。room_night 数量为房间×晚数；person_day 为人数×行程天数；total 数量固定1。'
            '每条cost注明category（rail铁路、lodging住宿、food餐饮、local_transport市内交通、tickets门票、reserve预留、other其他）。'
            '预算费用必须包括往返铁路、住宿、餐饮、市内交通、门票、预留，不重复计费。'
            '活动按每天时间先后排列。普通游览按参考时段安排，时段包含短途移动；只有真实车次、进站和确认预约等固定活动，需要在其开始前完成接驳并留缓冲。'
            '例如12:45的固定预约需要接驳30分钟及缓冲15分钟，则前一项最晚12:00结束。普通13:30—15:30游览块可以包含先步行15分钟再参观，不必额外拆成13:45才能开始。'
            '退房、取行李、到站接驳、安检和候车是按发车时间倒排的安排，未确认预约时一律填fixed_time=false。待办事项可以提前或缩短；车次、已确认预约和发车前必要时间必须保留。同一铁路站统一使用站名，不把进站候车当成另一段地面交通。'
            '参照实用路书的时段写法：普通游览、吃饭、闲逛用上午/下午或约13:30—15:30等大致时段，time_label填写参考时段，时间边界优先取整到15或30分钟。普通时间块包含到该景点的短途接驳，可现场缩短或删减；不要为每次步行再插入精确到分钟的空档。真实车次、进站及已确认预约仍精确核对，已确认固定预约填写fixed_time=true，不给未预约场馆伪造固定预约。单列接驳活动填写includes_transfer=true，location填写抵达地点；紧接着的同地活动不要重复计算接驳。铁路换乘等待已经在两段车次之间，不重复加等待耗时。铁路由服务端根据日期、人数、换乘余量和预算从已查候选中选择。采用 verified_rail_choices，围绕所选车次安排普通活动；选择中转时按 railway.notes 说明是直达不可用，还是已知票价超预算后补查到更经济的班次。'
            '每个活动填写具体location地点名、city所属城市和travel_mode（walking/driving/transit）。铁路活动location为实际出发站，之后活动从列车到达站接驳。服务端将查高德逐段路线。'
            'transfer_minutes是从前项到本项的接驳时间；有查询用查询值，无路线结果时根据地点距离、交通方式给合理规划估算并设transfer_reliability=estimate，文字写约XX分钟（规划估算），不要整页重复未知或可靠度未知。原地用餐休息可为0。铁路换乘等待已在时刻中包含，列车活动不重复计入接驳。活动时间带 +08:00 时区。'
            '详细程度对齐一份约七页的实用旅行路书，正文目标4500—7000个中文字符，不能只写简短概括。'
            'summary 用150—250字说明住宿基地、每天动线、节奏和取舍。每一天提供 daily_guides：主题、120—200字主线说明、晚到疲劳删减、雨天备选和现场贴士，各项具体到当日活动。'
            '每天按可用时间安排约4—7个有意义的时间块，覆盖交通/寄存行李/游览/用餐/休息/返程，不为凑数量增加不必要折返；晚到时可以减少，但解释原因。'
            '每个 activity 必须写 transportation（方式与耗时可靠度）、cost_notes（费用口径、未知或估算）、reservation（是否需确认预约及渠道）、reason（为什么此时这样安排，至少40字）、practical_tips（1—2条可执行提醒），不能只给景点名。'
            'weather_strategy 至少120字，结合本次预报解释影响；weather_options至少3种信号，对应雨天、风大、疲劳等调整及费用变化，未知预报不得写成确定。'
            'weather_risk是服务端从真实预报和官方预警提取的风险，必须遵守。它属于保守的出行规划规则，不是自行发布的气象预警。'
            '每个activity填写weather_exposure=indoor/outdoor/transit/unknown，有风险的日期还必须填写具体weather_precautions。'
            '暴雨、暴雪、雷暴、台风等高风险时段取消或替换户外游览、登山、临水、水上等活动，不能仅写注意安全或带伞就保留原活动。'
            '替换后title和location写真实的新活动，不保留旧登山/海边标题再声称室内；不得编造场馆开放、车次停运或已改签。'
            '极端官方预警要求停止自动发布安排并与用户确认改期，不擅自改原日期或目的地。预报未覆盖与预警未接入都不能当作无风险。'
            'stay_guide至少2个住宿区域或候选的对比，说明位置、优势、代价、适合人群和房价/房态未知边界；dining_guide至少2个餐饮区域或风格建议，遵守饮食偏好，分别给取舍与消费可靠度。'
            'transport_legs 至少4行，分别说明去程铁路、到达接驳、返程进站和返程铁路的路段、方式、时间、费用可靠度与换乘注意；没有证据不能编造直达或换乘站。'
            'transport 至少4条详细说明往返铁路、是否需中转、进出市区、候车和行李的安排；无车次证据时只能给条件式方案，不编造班次。'
            '铁路证据中的 railway.journeys 是已核实的车次快照，recommended=true 表示按本次人数、坐席和规划换乘余量选出的建议班次，并不代表已购票。'
            '有推荐班次时，summary、daily_guides、transport_legs和交通说明必须写明每一段车次号、具体日期、出发站/到达站及出发/到达时间，中转逐段写；不能泛称坐高铁或自行去12306查询。'
            '必须把每个推荐班次的每一段写成一个activity，rail_segment_id与证据中的segments.id一致，start/end严格等于该段departure/arrival。所有游览、用餐和进站接驳必须围绕真实乘车时刻安排，首日晚到就删减游览，不得凭空上午抵达。'
            '不要重复安排与列车重叠的寄存、进站或游览。两段中转之间可安排等待，不把铁路已包含的换乘时间再次加到列车活动前。'
            '没有推荐班次时明确说明约束未满足的原因；可以显示真实候选及其风险，不能改写候选的时间/日期、虚构车次或声称余票足够。'
            'rail_journeys与rail_query_notes由服务端从真实证据注入，无需生成；车次号、席别票价及余票只能引用铁路快照。不同方向或车段费用不同，应逐段加总，必要时铁路费用用total整项口径，不把某一车段价格当成全程价。'
            '推荐车段的suggested_seat是当前有足够坐席中价格最低的席别。费用与说明要采用这个席别，不能把无票的二等座当作已经可以买到的建议。'
            'budget_advice 至少3条具体节省/升级取舍；booking_timeline至少4步，时间提醒依实际出发日期，不承诺未经证实的固定预售规则；packing_list至少6项、checklist至少6项、trip_tips至少3项。'
            '所有面向读者的文字使用自然中文，不输出数据库字段名、代码变量、执行框架、错误码、原始JSON或模型自述。'
            '用户PDF只提供体例参考，不能照抄旧价格、旧预约规则或三天住三晚等错误。所有具体资源、金额、日期都必须来自本次方案或清楚标识的估算。'
            'diagnostic若存在，表示上次未解决的具体冲突；首次生成也要优先处理这些项。旧冲突不是新天气或新车次证据，所有资源仍以本次查询为准。'
            '你应优先自行决定如何在原条件内解决，逐项依据repair_targets的原因和时间下界修复，并核对修改对后续活动、费用和正文的影响。'
            '若attempts显示局部修复反复失败，本次必须换一种安排并重新编排全部行程，主动减少非必要折返和可选景点，而不是重复上次安排或转交用户。'
            '不得擅自更改用户预算、日期、人数、房间、硬约束或真实列车时刻；不能为通过校验虚构价格、开放时间或降低接驳和缓冲。'
            'repair 时逐条处理关联项，保留已满足的约束。返回严格符合 Plan schema 的 JSON：'+str(Plan.model_json_schema()))
        if req.transport_mode=='driving':
            prompt=('你是旅行 Supervisor，依据本次真实证据合成或修复自驾详细路书。服务端管理需求、需求版本和方案版本，不得修改。'
                '本次为自驾，不查询火车高铁，不输出车次、车站乘车、座位、余票、铁路预售或购票内容；往返驾驶事实只引用服务端注入的verified_driving_journeys。'
                '酒店、景点、餐厅等资源仍可能需要预约，未知房态、营业时间和票价必须保留未知，不得编造。费用采用预算预核的来源范围，区分实际查询与规划估算。'
                '费用按category和basis提交：lodging住宿、food餐饮、local_transport市内交通、tickets门票、reserve预留、other其他；自驾过路费只在服务端返回明确金额时计入，油费、停车费和临时费用未报价就写待核实，不填零。'
                'person数量为人数，person_direction数量为人数×2，room_night数量为房间×实际住宿晚数，person_day数量为人数×天数，total固定1；不得重复计费。'
                'verified_driving_journeys包含真实地图往返路线。verified_time_skeleton已经根据驾驶时长和休息预留计算到达、离开及各日可用窗口，普通活动必须落在窗口内。'
                '去程可安排08:00出发、途中每连续驾驶约2小时休息一次，抵达后先停车、入住或休息，再按剩余时间安排活动；返程日先预留退房、取行李、加油和驾驶缓冲，不足半天不安排跨区游览。'
                '每日 attraction 按地理位置聚类，同一区域连续游览，跨区域优先自驾，只有很近且合适的点之间才步行；不为一家餐馆或一个景点往返跨区。服务端会重新查询高德逐段路线并统一求解。'
                '每天约4—7个有意义时间块，覆盖到达/退房、游览、用餐、休息、停车与返程；疲劳或晚到时减少可选点位并解释。必须包含车辆检查、休息、停车、行李和实际地址核对等可执行提醒。'
                '每个活动写具体location、city、travel_mode（walking/driving/transit，但本地跨点移动应优先walking或driving）、min_duration_minutes、weather_exposure、transportation、cost_notes、reservation、reason至少40字、practical_tips。'
                '普通游览和餐饮使用参考时段，time_label填上午/下午/晚上参考时段，时间边界优先15或30分钟；活动块可包含短途移动，已确认预约才fixed_time=true，不要伪造预约。'
                '驾驶活动driving_journey_id必须引用注入路线id，start/end由服务端校正，location为起点，origin_location/destination_location分别写起终点，optional=false、travel_mode=driving、weather_exposure=transit。'
                '不得创建rail_segment_id或任何铁路活动。transport_legs和transport写明去程自驾、到达后停车/接驳、当地每日动线、返程加油/取行李/返程自驾；距离、时长和过路费只能引用路线事实。'
                '详细程度对齐约七页实用路书，正文4500—7000中文字符。summary 150—250字；daily_guides每天写主题、120—200字主线、晚到删减、雨天备选及停车/休息贴士。'
                'weather_strategy至少120字并结合预报，weather_options至少3种雨天、风大、疲劳调整信号；遵守天气硬风险，高风险时实际替换户外活动，不编造停运或停业。'
                'stay_guide至少2个住宿区域候选，说明位置、停车便利、优势、代价和房态房价边界；dining_guide至少2个区域或风格，遵守饮食偏好并说明消费可靠度。'
                'budget_advice至少3条、booking_timeline至少4步、packing_list至少6项、checklist至少6项、trip_tips至少3项。清单只核对车辆、证件、住宿和景点预约，不核对车票。'
                '所有面向读者的文字使用自然中文，不输出字段名、错误码、原始JSON或模型自述。diagnostic是上次冲突，优先换方法解决，不重复无效修复；不得擅自改预算、日期、人数、房间或硬约束。'
                '输出严格符合Plan schema的JSON：'+str(Plan.model_json_schema()))
        model_evidence=model_sources(evidence)
        data=dict(requirements=req.model_dump(mode='json'),evidence=model_evidence,version=version,previous=previous,diagnostic=diagnostic,weather_risk=weather,
            required_quantities={'person':req.people,'person_direction':req.people*2,'room_night':req.rooms*(req.returning-req.departure).days,'person_day':req.people*((req.returning-req.departure).days+1),'total':1})
        data['verified_rail_choices']=[j.model_dump(mode='json') for j in journeys if j.recommended]
        from .journey_time import skeleton
        data['verified_time_skeleton']=skeleton(req,journeys)
        if req.transport_mode=='driving':
            data['verified_driving_journeys']=[j.model_dump(mode='json') for j in driving_journeys if j.recommended]
            data['driving_query_notes']=driving_notes
            data['verified_time_skeleton']=driving_skeleton(req,driving_journeys)
            if data['verified_time_skeleton']:
                data['required_quantities']['room_night']=req.rooms*data['verified_time_skeleton']['lodging_nights']
                prompt+=' verified_time_skeleton由本次往返驾驶路线计算，窗口已含休息预留；去程驾驶本身占08:00后的固定时长，普通活动不能与它重叠。单程驾驶超过10小时时必须先由服务端征求用户增加天数或确认中途停留，不得硬排。'
            prompt+=' verified_driving_journeys是唯一可用城际路线；没有路线时保留unknowns并等待用户，不虚构距离、时长或收费。'
        if data['verified_time_skeleton'] and req.transport_mode!='driving':
            prompt+=(' verified_time_skeleton由真实车次计算。先在arrival与leaving之间的可用时间安排目的地活动，跨夜列车占用完整连续时间。'
                 '早班返程日优先退房、接驳和候车；没有半天时间就不排跨区游览。普通餐馆、休息和建议景点均为可替换项，'
                 '不得仅为保留推荐把它们标成不可删的硬约束。实际酒店晚数见lodging_nights，车上过夜不要重复算酒店。')
        preflight = (diagnostic or {}).get('budget_preflight', {})
        data['budget_preflight'] = preflight
        from .places import candidates
        data['verified_places']=candidates(evidence)[:80]
        prompt+=(' verified_places 是真实查询返回的具名地点。location优先逐字选用其中的name，city用对应city；'
                 '住宿入住、退房和取行李统一采用同一家已选酒店的确切名称。不要写“附近酒店”“同类住宿”“周边餐馆”或把多个景点拼在location里。'
                 '就近用餐尚未选定餐馆时，location沿用所在的具体景点或酒店作为动线落点，title注明就近用餐；不虚构餐馆名称。'
                 'place_reference由服务端按真实地点提供，不得自行生成。')
        if req.transport_mode!='driving':
            prompt+=' 返程到达原出发城市的车站即为本次日程结束；不要在接近午夜到站后强制追加跨越returning日期的返家活动，接驳费用仍保留在市内交通预算。'
            prompt+=' 关键数字优先使用事实引用：{{fact:req:budget_cents}}、{{fact:req:departure}}、{{fact:req:returning}}、{{fact:req:destination}}；服务端会渲染。交通时刻只能引用verified_rail_choices。明确出发地点origin_location、抵达地点destination_location。明确用户必去活动标optional=false；其他活动可删减。不爬山等明确约束必须实际遵守，少走路则优先选择查询支持的合适交通。'
        else:
            prompt+=' 关键数字优先使用事实引用：{{fact:req:budget_cents}}、{{fact:req:departure}}、{{fact:req:returning}}、{{fact:req:destination}}；驾驶距离与时间只能引用verified_driving_journeys。明确用户必去活动标optional=false；其他活动可删减，硬约束必须实际遵守。'
        if req.destination_location:
            data['destination_weather_area']=req.weather_area
            prompt+=' destination_location 是已核实的目的地。路书注明省、市或自治州及区县，保留 name，住宿和游览围绕该地点。'+('已查到的铁路站和景区是不同地点时明确安排双向接驳。' if req.transport_mode!='driving' else '安排从实际下高速或抵达地点到住宿、景区的自驾接驳，并核对停车。')+'若 kind=spot，安排至少一个独立游览活动，location 或 title 包含核实后的景区名并设为必去；遇天气硬冲突如实说明。活动 city 使用实际所在区县或城市，景区周边使用 destination_weather_area。'
        from .repair import PlanPatch
        strategy_instruction='修复时先定位原因并换可执行方法，不只移动时间。diagnostic.repair_targets.route_alternatives是实际地图查询的替代交通，先检查是否符合用户交通偏好和硬约束，再选择并同步travel_mode、transportation、cost_notes和费用项目；票价未知不能写成免费或已知。next_actions提供换交通、就近候选、调整顺序、减少可选绕行等次序；上次失败的方法不要重复。原有已确认预算、日期、人数、房间和硬约束保持不变，不得编造新地点或报价。'
        if preflight:
            strategy_instruction += (' budget_preflight是服务端已经核算的必要费用与已查价格，余额是上限。必要费用有未知项时请保守安排，'
                                     '优先就近、'+('步行或自驾' if req.transport_mode=='driving' else '公共交通')+'和明确低成本候选。住宿优先选实际查询且有适用报价的住宿地点，活动与费用关联只需提交门票的activity_ids。'
                                     '金额由服务端根据来源生成。costs只提交分类、计费口径与活动关联，unit_cents留空；正文也不写自行估出的金额。')
            strategy_instruction += (' budget_preflight.allocation是开支控制目标，先按每间夜、每人每天的目标寻找经济候选，'
                                     '不能将控制目标写成实际房价或已核实总价。首版就选满足条件的经济资源，不先安排昂贵方案再要求用户加预算。'
                                     '需要压缩时必须替换具体资源或取消可选收费活动，逐项说明替换依据；仅改说明不算节省。')
        prompt+=strategy_instruction
        prompt+=' diagnostic.next_strategy 是本轮应优先尝试的方法；结合 attempts 中的结果换方法，不重复只改说明而不改活动或费用的无效修复。'
        prompt+=' diagnostic.budget_target 若存在，表示超预算超过400元，需要实质节省：优先原预算内安排，至少压到maximum_total_cents以内；使用新查到的经济住宿、'+('自驾顺路餐饮和停车便利住宿' if req.transport_mode=='driving' else '公共交通和平价餐饮')+'，保留完整费用与已确认约束，不能通过改标签、漏项或无依据降价满足目标。'
        prompt+=('本轮输出是供约束求解器选择的候选行程：start/end仅作为建议，最终顺序、时段、数量和费用合计由服务端统一计算。'
                 '所有非铁路活动填写min_duration_minutes，表示合理的最少现场停留时间，不能将大型景区压成十几分钟；不包括交通耗时。'
                 '明确的必去项目、必要用餐、取行李、退房与'+('到达停车' if req.transport_mode=='driving' else '进站')+'设optional=false。'
                 'visit_windows只能填写本次来源确实提供的开放时间，必须带对应evidence_ids；没有来源则留空，不能编造营业时间。'
                 '独立景点门票填写category=tickets并用activity_ids关联相应活动编号；不把全程交通住宿或预留绑定到可选景点。'
                 '普通活动的具体起止时刻只写在activities，不在summary、reason、practical_tips等段落重复，以免求解重排后正文残留旧时刻。'
                 '接驳由服务端重新查询；不得输出computation或将transfer_before_start设为true。'
                 'diagnostic中的SCHEDULE_INFEASIBLE表示当前候选组合无可行解，应根据computation中的冲突换候选或跨天重排；'
                 'SCHEDULE_SEARCH_LIMIT表示求解超时，不能宣称行程不可能。')
        if previous:data['repair_schema']=PlanPatch.model_json_schema()
        repair_instruction=strategy_instruction+'你是小序，优先自行解决旅行方案的实际冲突。先依据diagnostic.repair_targets决定具体调整，再输出修改字段。返回 {activity_updates:[{id,...变化字段}],activity_removals:[要删减的非铁路活动id],activity_additions:[符合Activity结构的完整新增活动],cost_updates:[{id,...变化字段}],sections:{...确实需要更新的正文段落}}。禁止修改需求、版本和真实铁路时刻/席别；时间冲突可提前、挪动、缩短或删减可调整的非铁路活动，也可新增真实列车漏排的活动或替代活动。不能仅将下一活动推迟导致后续赶不上列车；接驳与缓冲使用本次路线数据，不能调低来掩盖冲突。新增编号唯一，删除的活动不能再修改；不要删除用户明确要求保留的活动。sections同步更新summary、daily_guides、transport、transport_legs、unknowns等正文，不放activities或costs。预算不足先检查计费数量，再在原预算内选择证据支持的更经济安排或减少可选开支，不能凭空降报价或省略必要费用。对WEATHER冲突必须实际替换高风险户外活动为已查询的室内候选或住宿休息，同步更新title、location、weather_exposure、weather_precautions、日程正文和费用；不能仅补安全提醒，不能改天气证据，不能将海边登山强标为室内。处理diagnostic标为fail的项及其关联变化，保留已满足的约束。'
        if req.transport_mode=='driving':
            repair_instruction=strategy_instruction+'你是小序，修复自驾方案的实际冲突。返回 {activity_updates:[{id,...变化字段}],activity_removals:[可删减活动id],activity_additions:[完整Activity],cost_updates:[{id,...变化字段}],sections:{summary,daily_guides,transport,transport_legs,unknowns等正文}}。不得修改需求、版本、verified_driving_journeys、城际驾驶活动或任何铁路内容。围绕到达/离开窗口调整普通活动，提前、缩短或删除可选项目，不能推迟固定驾驶；按地理聚类重排，减少跨区往返，遵守休息、停车、行李和加油需要。不得添加车次、座位、余票或购票任务。费用先核对数量，再换证据支持的经济住宿或取消可选开支，不编造油费、停车费或过路费。天气冲突必须实际替换高风险户外活动并同步正文，不能只加提醒。处理全部fail项，保留已满足约束。'
        for revision in range(2):
            try:
                if previous:
                    patch=await self.model.json(repair_instruction,data,max_tokens=7000)
                    patch=PlanPatch.model_validate(patch).model_dump(mode='json',exclude_unset=True)
                    result=dict(previous)
                    from .repair import apply_activity_patch
                    result['activities']=apply_activity_patch(previous,patch,{s.id:s for j in journeys for s in j.segments},
                        {a['id'] for a in previous['activities'] if a.get('driving_journey_id')})
                    changes={x['id']:x for x in patch.get('cost_updates',[])}
                    if len(changes)!=len(patch.get('cost_updates',[])) or not changes.keys()<={x['id'] for x in previous['costs']}:raise ValueError('费用修改引用了不存在或重复的编号')
                    result['costs']=[{**x,**changes.get(x['id'],{})} for x in previous['costs']]
                    result.update({k:v for k,v in patch.get('sections',{}).items() if k not in ('requirements','activities','costs','version','requirement_version','rail_journeys','rail_query_notes','driving_journeys','driving_query_notes')})
                else:
                    result=await self.model.json(prompt,data,max_tokens=24000)
                result.update(version=version,requirement_version=req.version,requirements=req.model_dump(mode='json'),schedule_mode='detailed',computation={},budget_preflight=preflight,time_skeleton={})
                result.update(rail_journeys=[j.model_dump(mode='json') for j in journeys],rail_query_notes=rail_notes,
                    driving_journeys=[j.model_dump(mode='json') for j in driving_journeys],driving_query_notes=driving_notes)
                plan=Plan.model_validate(result)
                if req.transport_mode=='driving':
                    from .driving import driving_costs
                    plan.costs=[c for c in plan.costs if c.id not in ('driving_tolls','driving_fuel_parking') and c.category!='rail']
                    plan.costs.extend(driving_costs(req,evidence))
                else:
                    from .railway import recommended_rail_cost
                    rail_cost=recommended_rail_cost(journeys,req.people)
                    if rail_cost:
                        plan.costs=[c for c in plan.costs if c.category!='rail' and c.basis!='person_direction' and not any(w in c.label for w in ('铁路','高铁','火车','往返交通','往返车票'))]
                        plan.costs.append(rail_cost)
                warnings=[str(e.get('provider','查询'))+'：'+m for e in evidence for m in e.get('missing',[]) if '失败' in m]
                plan.unknowns=list(dict.fromkeys([*plan.unknowns,*warnings]))
                return plan
            except ValidationError as error:
                data['format_errors']=[{'field':'.'.join(map(str,e['loc'])),'type':e['type']} for e in error.errors(include_input=False,include_url=False)]
                if revision:raise ExecutionError('PLAN_FORMAT_INVALID','planner',diagnostic={'format_errors':data['format_errors']}) from None
                prompt+=' 上次字段格式错误，请修正后重新返回完整合法方案，不要改变已确认需求。'
            except ValueError as error:
                data['patch_errors']=str(error)
                if revision:raise ExecutionError('PLAN_FORMAT_INVALID','planner',diagnostic={'patch_error':str(error)}) from None
            except RuntimeError as error:
                if str(error)!='MODEL_INVALID_JSON':raise
                if revision:raise ExecutionError('PLAN_FORMAT_INVALID','planner',diagnostic={'format_errors':[{'type':'invalid_json'}]}) from None
                prompt+=' 上次输出不是合法 JSON，请重新返回完整 JSON 方案。'
