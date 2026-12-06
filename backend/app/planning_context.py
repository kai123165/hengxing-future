"""Bound model context to useful tool facts while retaining full evidence in storage."""
import json


GEOMETRY_FIELDS = {'polyline', 'steps', 'tmcs', 'photos', 'pics', 'indoor_map', 'shape'}
MANAGED_PLAN_FIELDS = {'requirements', 'version', 'requirement_version', 'computation', 'budget_preflight',
                       'time_skeleton', 'rail_journeys', 'rail_query_notes', 'driving_journeys', 'driving_query_notes',
                       'candidate_activities','candidate_costs','deferred_activities'}


def compact_payload(value):
    if isinstance(value, list):
        return [compact_payload(item) for item in value]
    if not isinstance(value, dict):
        return value
    if value.get('structuredContent'):
        return compact_payload(value['structuredContent'])
    if isinstance(value.get('content'), list):
        blocks = []
        for block in value['content']:
            if block.get('type') != 'text':
                continue
            text = block['text']
            try:
                blocks.append(compact_payload(json.loads(text)))
            except json.JSONDecodeError:
                blocks.append({'text': text})
        return blocks[0] if len(blocks) == 1 else blocks
    result = {}
    for key, item in value.items():
        if key in GEOMETRY_FIELDS:
            continue
        result[key] = compact_payload(item)
    return result


def rail_context(railway):
    from .railway import rail_options
    journeys = railway.get('journeys', [])
    selected = rail_options(journeys)
    return {**{k: compact_payload(v) for k, v in railway.items() if k != 'journeys'},
            'journeys': selected,
            'omitted_alternatives': len(journeys)-len(selected)}


def place_context(result):
    from .opening_hours import _records
    places = []
    identities = set()
    for row in _records(result):
        if not row.get('name'):
            continue
        identity = (row.get('id'), row['name'], row.get('address'))
        if identity in identities:
            continue
        identities.add(identity)
        places.append(compact_payload(row))
    return {'places': places, 'omitted_places': 0}


def previous_context(plan,scope=None):
    result={key: [compact_payload(item) for item in value] if key in ('activities', 'costs') else compact_payload(value)
            for key, value in plan.items() if key not in MANAGED_PLAN_FIELDS}
    if scope and scope['local']:
        affected=set(scope['allowed_activity_ids'])
        prose={'reason','alternative','practical_tips','cost_notes','transportation'}
        result['activities']=[activity if activity['id'] in affected else
                              {key:value for key,value in activity.items() if key not in prose}
                              for activity in result['activities']]
    return result


STRUCTURE_FIELDS={'base','activities','costs','weather_strategy','weather_options','unknowns'}


def planning_schema(*,structural=False):
    from .contracts import Plan
    schema = Plan.model_json_schema()
    schema['properties'] = {key: value for key, value in schema['properties'].items() if key not in MANAGED_PLAN_FIELDS}
    if structural:
        schema['properties']={key:value for key,value in schema['properties'].items() if key in STRUCTURE_FIELDS}
        activity=schema['$defs']['Activity']
        deferred={'alternative','practical_tips','time_label','place_reference','transfer_predecessor_id','transfer_before_start','constraint_source'}
        activity['properties']={key:value for key,value in activity['properties'].items() if key not in deferred}
    schema['required'] = [key for key in schema['required'] if key not in MANAGED_PLAN_FIELDS]
    definitions = schema.pop('$defs')
    used = set()

    def visit(value):
        if isinstance(value, list):
            for item in value:
                visit(item)
        elif isinstance(value, dict):
            if '$ref' in value:
                name = value['$ref'].split('/')[-1]
                if name not in used:
                    used.add(name)
                    visit(definitions[name])
            for item in value.values():
                visit(item)

    visit(schema)
    schema['$defs'] = {key: value for key, value in definitions.items() if key in used}
    return without_provenance(schema)


def without_provenance(schema):
    """Source identity is assigned by the server, alongside versions and snapshots."""
    owned={'evidence_ids','place_reference','transfer_predecessor_id','constraint_source'}
    if isinstance(schema,list):return [without_provenance(v) for v in schema]
    if not isinstance(schema,dict):return schema
    result={k:without_provenance(v) for k,v in schema.items()}
    if 'properties' in result:
        result['properties']={k:v for k,v in result['properties'].items() if k not in owned}
        if 'required' in result:result['required']=[k for k in result['required'] if k not in owned]
    return result


def structure_instruction(mode):
    common=(
        '你是旅行Supervisor，依据本次完整证据规划可求解的行程结构。当前仅执行结构规划阶段，完整正文在排程通过后生成。'
        '不得修改已确认的需求、预算、日期、人数、房间与硬约束；时刻、价格、地点、营业状态、库存和预约不能编造。'
        '费用必须覆盖必要支出，不重复计费。category使用lodging住宿、food餐饮、local_transport市内交通、tickets门票、reserve预留、other其他；铁路另用rail。'
        '金额单位为分；未知报价保留null，不按免费处理。person数量为人数、person_direction为人数×2、room_night为房间×实际住宿晚数、person_day为人数×天数、total为1。'
        '资源价格区分实时报价、地点参考价和估算，地点参考价不代表目标日期可订价格。采用预算预核的来源与口径，不能凭空降价以通过预算。'
        'activities只安排实际交通路线、游览、吃饭和回酒店休息；入住手续、退房、取寄行李、安检、候车、下车出站写作最终提醒，不创建独立时间块。'
        '活动填写具体location、city、travel_mode、min_duration_minutes、接驳和缓冲、weather_exposure、预约可靠度、cost_notes及简要reason，详细看点和practical_tips留待正文阶段。'
        '普通活动按参考时段安排，可包含短途接驳；真实交通与已确认预约严格核对。只有真实已确认预约才设fixed_time=true，不将模型建议变成不可删要求。'
        'transfer_minutes为前项到本项的实际接驳，有查询按查询；无结果只能明确标为estimate或unknown，不能调低接驳或缓冲掩盖冲突。单列接驳用includes_transfer=true、location为抵达地点、min_duration_minutes=1；此处min_duration_minutes只表示到达后停留，不再把路途时间填入，同地后续活动不重复接驳。'
        '活动时刻带+08:00，普通活动围绕verified_time_skeleton的实际到达、离开及每日可用窗口，住宿晚数采用lodging_nights，不把车上过夜算酒店。'
        'weather_risk来自真实预报与官方预警。暴雨、暴雪、雷暴、台风等高风险时段实际取消或替换户外、登山、临水活动，不得只补提醒或把户外强标室内。'
        '替代地点需证据支持，具体修改title、location、weather_exposure和费用；未知预报与未接入预警不能当作无风险，极端预警不自动发布正常行程。'
        'weather_strategy和weather_options先表达可执行的天气调整决策，具体长篇解释留待正文。'
        'diagnostic是上次冲突，优先依据根因、时间下界及repair_targets换可执行方法，不把旧冲突当成新天气或资源证据。保留已满足的约束，不反复输出同一无效安排。'
        '所有文字自然中文，不输出思维链；只返回schema列出的字段。')
    if mode=='driving':
        return common+(
            '本次为自驾，不查询或输出车次、座位、余票、铁路购票事项。城际路线仅引用verified_driving_journeys，driving_journey_id匹配已核实路线。'
            '驾驶时间、距离和过路费采用真实地图结果，未报价的油费、停车费保留未知。按verified_time_skeleton安排途中休息、抵达、离开和游览窗口。'
            '单程驾驶超过10小时必须由服务端确认增加天数或中途停留；不可硬排。当地跨区域优先driving，极近距离可walking，同区域连续安排，避免跨区折返。')
    return common+(
        '铁路时刻仅引用verified_rail_choices中recommended建议班次的segments，每段都生成独立乘车活动，rail_segment_id逐字对应，start/end严格等于departure/arrival。'
        'recommended不代表已购票；采用suggested_seat对应的有足够坐席席别，逐段加总票价，不能以无票席别或单段票价冒充往返价格。'
        '所有接驳、游览与用餐围绕真实车次，晚到首日减少游览，早班返程留够接驳与缓冲，不能虚构更早抵达或推迟列车。'
        '铁路中转等待包含在两段车次之间，不重复计算。其他真实班次保留为候选，不能自行改日期、余票、时刻；按railway.notes解释直达或更经济中转的选择。')


def factor_context(data):
    """Keep original provenance inline; synthetic fact IDs are not model inputs."""
    from copy import deepcopy
    return deepcopy(data)


def expand_context(data):
    """Losslessness check and a way for non-model consumers to read fact references."""
    facts=data.get('context_facts',{})
    def expand(item):
        if isinstance(item,dict):
            if set(item)=={'$fact'} and item['$fact'] in facts:return expand(facts[item['$fact']])
            return {k:expand(v) for k,v in item.items()}
        if isinstance(item,list):return [expand(v) for v in item]
        return item
    return expand({k:v for k,v in data.items() if k!='context_facts'})


def budget_context(preflight, previous=None):
    """Show a compact hotel comparison while keeping accounting inputs intact."""
    if not preflight:
        return preflight
    selected = {a['location'] for a in previous['activities']} if previous else set()
    references = sorted(preflight['hotel_references'], key=lambda row: (
        row['location'] not in selected, row['price_status'] != 'reference_only', row['location']))
    return {**preflight,
            'hotel_references': [{key: value for key, value in row.items() if key != 'note'} for row in references],
            'hotel_reference_scope': '地点参考价，不代表目标入住日期、房型和房间数量的可订报价。',
            'omitted_hotel_references': 0}
