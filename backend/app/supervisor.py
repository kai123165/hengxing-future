from .contracts import CAPABILITIES, Plan, Task
from .errors import ExecutionError
from pydantic import ValidationError


def model_sources(evidence):
    """Keep full source snapshots in storage, omit map geometry from model context."""
    import json
    from .local_routes import route_minutes
    from .planning_context import compact_payload, rail_context, place_context
    result=[]
    for e in evidence:
        values=e.get('values',{})
        if values.get('tool') in ('maps_geo', 'maps_text_search', 'maps_search_detail'):
            continue
        if 'rental' in values:
            values={'rental':values['rental']}
        elif 'driving' in values:
            driving=values['driving']
            values={'driving':{**driving,'journeys':[{key:value for key,value in journey.items() if key!='polyline'}
                for journey in driving.get('journeys',[])]}}
        elif 'railway' in values:
            values={'railway':rail_context(values['railway']),'errors':values.get('errors',[])}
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
        else:
            values=compact_payload(values)
            if 'responses' in values:
                values['responses'] = [
                    {**response, 'result': place_context(response['result'])}
                    if response.get('tool') in ('maps_text_search', 'maps_around_search', 'maps_search_detail')
                    else response for response in values['responses']]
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
        return [Task(task_id=domain,capability=domain,requirement_version=req.version) for domain in CAPABILITIES]
    async def plan(self, req, evidence, version, previous=None, diagnostic=None):
        if previous:
            from .planning_candidates import planning_view
            previous=planning_view(Plan.model_validate(previous)).model_dump(mode='json')
        from .planning_context import planning_schema
        from .railway import evidence_rail,rail_options
        from .driving import evidence_driving
        from .journey_time import driving_skeleton
        journeys,rail_notes=evidence_rail(evidence)
        journeys=rail_options(journeys)
        driving_journeys,driving_notes=evidence_driving(evidence)
        from .weather_risk import analyze
        weather=analyze(evidence,req)
        from .planning_context import structure_instruction
        prompt=structure_instruction(req.transport_mode)+' 返回JSON：'+str(planning_schema(structural=True))
        if req.rental_car:
            prompt+=(' 本轮租车证据仅用于门店和接驳比较。保留城际交通方式；门店候选未经用户确认时不得作为已经预订的取还车安排，不可根据地图推断有车、价格或营业时间。预算说明明确租车费用待核实。')
        model_evidence=model_sources(evidence)
        data=dict(requirements=req.model_dump(mode='json'),evidence=model_evidence,version=version,previous=previous,diagnostic=diagnostic,weather_risk=weather,
            required_quantities={'person':req.people,'person_direction':req.people*2,'room_night':req.rooms*(req.returning-req.departure).days,'person_day':req.people*((req.returning-req.departure).days+1),'total':1})
        knowledge=[]
        for item in evidence:
            payload=item.get('values',{}).get('knowledge') if isinstance(item,dict) else None
            if payload:
                knowledge.append({'evidence_id':item.get('id'),**payload})
        if knowledge:
            data['knowledge_evidence']=knowledge
            data['knowledge_evidence_ids']=[item['evidence_id'] for item in knowledge]
            prompt+=(' knowledge_evidence 是本地静态城市资料，可引用城市背景、主题标签与实用提示；引用时带对应 evidence_id。'
                     '它不是实时开放、价格、天气、库存或可订状态，缺失内容保持未知，不得补写。')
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
        from .itinerary_policy import content_targets
        data['daily_content_targets']=content_targets(req,data['verified_time_skeleton'])
        prompt+=(' daily_content_targets按真实抵达/离开窗口给出每日内容目标。轻松游默认每天2个主要景点，时间充足再给第3个就近可选点；'
                 '每个景点独立成项，不把两个地名拼成一个活动或用交通、酒店休息凑数。到达或离开不足半天时按目标减量，并说明限制。'
                 '完整覆盖目的地午餐、晚餐，优先在景点或酒店附近就餐，不需要虚构餐馆或报价。'
                 '轻松不是只有一个短暂停留，也不是长距离步行；跨区优先查询支持的公共交通或出租车，超过30分钟步行应比较更合适的交通。'
                 '保留合理现场参观时长，交通时间不能算作游览时长；修复不能靠删除晚餐或删光景点来通过时间/预算校验。')
        preflight = (diagnostic or {}).get('budget_preflight', {})
        from .planning_context import budget_context
        data['budget_preflight'] = budget_context(preflight, previous)
        if data['diagnostic']:
            data['diagnostic'] = {key: value for key, value in data['diagnostic'].items()
                                  if key not in ('budget_preflight', 'repair_experiences')}
        from .places import candidates
        data['verified_places']=candidates(evidence)[:80]
        prompt+=(' verified_places 是真实查询返回的具名地点。location优先逐字选用其中的name，city用对应city；'
                 '回酒店休息和酒店接驳统一采用同一家已选酒店的确切名称。不要写“附近酒店”“同类住宿”“周边餐馆”或把多个景点拼在location里。'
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
        prompt+=' diagnostic.budget_target 若存在，表示超出本次预算允许范围，需要实质节省：优先原预算内安排，至少压到maximum_total_cents以内；使用新查到的经济住宿、'+('自驾顺路餐饮和停车便利住宿' if req.transport_mode=='driving' else '公共交通和平价餐饮')+'，保留完整费用与已确认约束，不能通过改标签、漏项或无依据降价满足目标。'
        prompt+=('本轮输出是供约束求解器选择的候选行程：start/end仅作为建议，最终顺序、时段、数量和费用合计由服务端统一计算。'
                 '所有非铁路活动填写min_duration_minutes，表示合理的最少现场停留时间，不能将大型景区压成十几分钟；不包括交通耗时。'
                 '明确的必去项目设optional=false。酒店手续、行李、出站与进站操作使用文字提醒。'
                 'visit_windows只能填写本次来源确实提供的开放时间，必须带对应evidence_ids；没有来源则留空，不能编造营业时间。'
                 '独立景点门票填写category=tickets并用activity_ids关联相应活动编号；不把全程交通住宿或预留绑定到可选景点。'
                 '普通活动的具体起止时刻只写在activities，不在summary、reason、practical_tips等段落重复，以免求解重排后正文残留旧时刻。'
                 '接驳由服务端重新查询；不得输出computation或将transfer_before_start设为true。'
                 'diagnostic中的SCHEDULE_INFEASIBLE表示当前候选组合无可行解，应根据computation中的冲突换候选或跨天重排；'
                 'SCHEDULE_SEARCH_LIMIT表示求解超时，不能宣称行程不可能。')
        if previous:data['repair_schema']=PlanPatch.model_json_schema()
        if previous:
            cost_ids=[cost['id'] for cost in previous['costs']]
            from .contracts import Cost
            cost_fields=Cost.model_json_schema()['properties']
            data['repair_schema']['properties']['cost_updates']['items']={
                'type':'object','properties':{**cost_fields,'id':{'type':'string','enum':cost_ids}},
                'required':['id'],'additionalProperties':False}
            data['editable_cost_ids']=cost_ids
        from .acceptance import compile_criteria, budget_allowance
        data['acceptance_criteria'] = compile_criteria(req)
        data['repair_experiences'] = (diagnostic or {}).get('repair_experiences', [])
        data['budget_allowance_cents'] = budget_allowance(req)
        if previous:
            from .planning_context import previous_context
            data['previous'] = previous_context(previous,(diagnostic or {}).get('repair_scope'))
        prompt += ' acceptance_criteria是已确认要求对应的验收条件，逐项落实。预算差额只按budget_allowance_cents处理，为0时严格不得超预算。'
        experience_guidance = ' repair_experiences仅供参考。判断适用条件和例外，以当前用户要求、本次资源证据和原有验证标准为准。'
        prompt += experience_guidance
        intent_guidance = ' 保留用户否定词和限制范围。轻松行程优先少折返、避免相邻活动过紧并留休息；拍照偏好体现在地点和时段。两者都不自行升级成硬约束或固定景点数量。'
        prompt += intent_guidance
        prompt += ' diagnostic.continuation若存在，protected_activities为原方案仍须保留的事项，重新生成完整方案时也要保留，固定预约的已确认时刻不可改变；交通事实采用本次证据。'
        prompt+=' 不生成寄存行李、退房、入住手续、进站安检、下车出站或候车的独立活动。安排主线地点间的路线、用餐、游览和回酒店休息，车次前的缓冲由服务端统一计算。'
        repair_instruction=strategy_instruction+'你是小序，优先自行解决旅行方案的实际冲突。先依据diagnostic.repair_targets决定具体调整，再输出修改字段。返回 {activity_updates:[{id,...变化字段}],activity_removals:[要删减的非铁路活动id],activity_additions:[符合Activity结构的完整新增活动],cost_updates:[{id,...变化字段}],sections:{...确实需要更新的正文段落}}。禁止修改需求、版本和真实铁路时刻/席别；时间冲突可提前、挪动、缩短或删减可调整的非铁路活动，也可新增真实列车漏排的活动或替代活动。不能仅将下一活动推迟导致后续赶不上列车；接驳与缓冲使用本次路线数据，不能调低来掩盖冲突。新增编号唯一，删除的活动不能再修改；不要删除用户明确要求保留的活动。sections同步更新summary、daily_guides、transport、transport_legs、unknowns等正文，不放activities或costs。预算不足先检查计费数量，再在原预算内选择证据支持的更经济安排或减少可选开支，不能凭空降报价或省略必要费用。对WEATHER冲突必须实际替换高风险户外活动为已查询的室内候选或住宿休息，同步更新title、location、weather_exposure、weather_precautions、日程正文和费用；不能仅补安全提醒，不能改天气证据，不能将海边登山强标为室内。处理diagnostic标为fail的项及其关联变化，保留已满足的约束。'
        if req.transport_mode=='driving':
            repair_instruction=strategy_instruction+'你是小序，修复自驾方案的实际冲突。返回 {activity_updates:[{id,...变化字段}],activity_removals:[可删减活动id],activity_additions:[完整Activity],cost_updates:[{id,...变化字段}],sections:{summary,daily_guides,transport,transport_legs,unknowns等正文}}。不得修改需求、版本、verified_driving_journeys、城际驾驶活动或任何铁路内容。围绕到达/离开窗口调整普通活动，提前、缩短或删除可选项目，不能推迟固定驾驶；按地理聚类重排，减少跨区往返，遵守休息、停车、行李和加油需要。不得添加车次、座位、余票或购票任务。费用先核对数量，再换证据支持的经济住宿或取消可选开支，不编造油费、停车费或过路费。天气冲突必须实际替换高风险户外活动并同步正文，不能只加提醒。处理全部fail项，保留已满足约束。'
        repair_instruction+=' diagnostic.repair_scope 指定本轮根因和允许修改的活动范围。先解决 instruction 对应根因，保留其他日期。constraint_sources 的 user/tool 是已确认约束，model 是可重新计算的建议。attempted_actions 是已经尝试的方法，给出不同的具体安排。存在已查替代路线时采用其实际耗时并同步费用。'
        repair_instruction+=' 本轮优先解决primary_repair_targets，其他repair_targets作为全程复核条件。repair_schema规定修改结构。cost_updates仅提交需要变化的费用，id逐字选自editable_cost_ids，未修改的费用沿用原表，不重新编号。patch_errors和format_errors是上次补丁被拒绝的具体原因，修正后仍返回局部补丁。'
        prompt+=(' 当前仅执行结构规划阶段。只返回schema列出的base、activities、costs、weather_strategy、weather_options、unknowns。'
                 '保留全部必要活动、选择依据、资源事实、费用与天气调整决策；活动reason先简述依据，详细游览建议、每日攻略及清单由排程通过后的正文阶段完整生成。'
                 '前面关于正文篇幅与攻略条数的要求在正文阶段落实，本阶段不要生成这些段落。')
        prompt+=' 所有事实与真实证据编号直接列在输入中；证据和资源引用由服务端绑定，无需生成临时编号。'
        repair_instruction+=' activities包含完整的可用候选；修改已有候选使用activity_updates，不要把已有编号再次作为新增活动。完整攻略在排程稳定后同步。'
        repair_instruction += intent_guidance + experience_guidance
        from .evolution import instructions
        prompt+=instructions('planner')
        repair_instruction+=instructions('planner')+instructions('repair')
        for revision in range(2):
            data['acceptance_criteria'] = compile_criteria(req)
            try:
                from .planning_context import factor_context
                model_data=factor_context(data)
                if previous:
                    patch=await self.model.json(repair_instruction,model_data,max_tokens=7000)
                    patch=PlanPatch.model_validate(patch).model_dump(mode='json',exclude_unset=True)
                    from .repair_control import validate_scope
                    validate_scope(previous,patch,(diagnostic or {}).get('repair_scope'))
                    result=dict(previous)
                    from .repair import apply_activity_patch
                    result['activities']=apply_activity_patch(previous,patch,{s.id:s for j in journeys for s in j.segments},
                        {a['id'] for a in previous['activities'] if a.get('driving_journey_id')})
                    changes={x['id']:x for x in patch.get('cost_updates',[])}
                    if len(changes)!=len(patch.get('cost_updates',[])) or not changes.keys()<={x['id'] for x in previous['costs']}:raise ValueError('费用修改引用了不存在或重复的编号')
                    result['costs']=[{**x,**changes.get(x['id'],{})} for x in previous['costs']]
                    result.update({k:v for k,v in patch.get('sections',{}).items() if k not in ('requirements','activities','costs','version','requirement_version','rail_journeys','rail_query_notes','driving_journeys','driving_query_notes')})
                else:
                    result=await self.model.json(prompt,model_data,max_tokens=24000)
                    for field,value in {'summary':'','transport':[],'lodging_food':[],'checklist':[]}.items():
                        result.setdefault(field,value)
                result.update(version=version,requirement_version=req.version,requirements=req.model_dump(mode='json'),schedule_mode='detailed',computation={},budget_preflight=preflight,time_skeleton={},candidate_activities=[],candidate_costs=[],deferred_activities=[])
                result.update(rail_journeys=[j.model_dump(mode='json') for j in journeys],rail_query_notes=rail_notes,
                    driving_journeys=[j.model_dump(mode='json') for j in driving_journeys],driving_query_notes=driving_notes)
                plan=Plan.model_validate(result)
                from .places import ground_model_sources
                plan=ground_model_sources(plan,evidence,previous)
                from .repair_control import constraint_sources
                sources={row['activity_id']:row['source'] for row in constraint_sources(plan)}
                for activity in plan.activities:
                    activity.constraint_source=sources[activity.id]
                    if activity.constraint_source=='model':
                        activity.fixed_time=False
                    elif activity.constraint_source=='user':
                        activity.fixed_time=True
                        activity.optional=False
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
                from .observations import observe
                observe('plan.format_correcting',fields=data['format_errors'])
                prompt+=' 上次字段格式错误，请修正后重新返回完整合法方案，不要改变已确认需求。'
                repair_instruction+=' 上次局部补丁未通过format_errors中的字段检查，按repair_schema纠正这些字段后返回局部补丁。'
            except ValueError as error:
                data['patch_errors']=str(error)
                repair_instruction+=' 上次局部补丁因patch_errors被拒绝。逐项核对活动编号与editable_cost_ids，费用只修改已有编号，保留其他已正确修改的内容。'
                if revision:raise ExecutionError('PLAN_FORMAT_INVALID','planner',diagnostic={'patch_error':str(error)}) from None
            except RuntimeError as error:
                if str(error)!='MODEL_INVALID_JSON':raise
                if revision:raise ExecutionError('PLAN_FORMAT_INVALID','planner',diagnostic={'format_errors':[{'type':'invalid_json'}]}) from None
                prompt+=' 上次输出不是合法 JSON，请重新返回完整 JSON 方案。'

    async def write_roadbook(self,plan,evidence,validation):
        from .roadbook_narrative import Narrative,apply_narrative,narrative_sources
        from .planning_context import factor_context,without_provenance
        from .semantic_review import review_data
        data=review_data(plan,plan.requirements,validation)
        data['evidence']=model_sources(narrative_sources(plan,evidence))
        data['transport_selection_notes']={'rail':plan.rail_query_notes,'driving':plan.driving_query_notes}
        data['retained_activity_notes']=[{'id':a.id,'practical_tips':a.practical_tips,'alternative':a.alternative,
            'reservation':a.reservation,'cost_notes':a.cost_notes} for a in plan.activities]
        instruction=(
            '你是小序，依据已经求解且完成确定性校验的行程，撰写完整、具体、自然中文的旅行路书正文。'
            '活动顺序、地点、时段、交通方式、费用、人数、房间、日期和约束已经确定，不得新增或修改。'
            '金额字段中cents单位为分，面向读者展示元时除以100；未知金额不按零计算，不重复计费。'
            '完整保留未知项及证据边界，未核实天气不得写成确定天气，价格参考不得写成实时报价或已预订。'
            '事实和真实来源直接列在输入中。证据身份由服务端根据本次资源绑定，不生成证据编号或引用别名。'
            '逐日daily_guides覆盖所有日期且每个日期一次，具体介绍当天地点、游览顺序的取舍、看点、雨天备选和实际执行贴士。'
            'activity_notes逐项覆盖输入中的全部活动id，reason至少40字，解释选择、游览内容和适合人群；practical_tips至少2条具体建议，alternative给出有依据的替代或缩短条件。'
            'summary解释旅行主题和关键取舍；transport、lodging_food提供进出市区及食宿建议。'
            'stay_guide、dining_guide各至少2项，比较区域或已查询候选的位置、优势、代价和适合人群，区分价格、营业和可订状态。'
            'weather_strategy至少120字，结合真实已知或缺失的天气信息解释调整，weather_options至少3种天气/疲劳信号及费用影响，不宣称已替换实际活动。'
            'budget_advice至少3条具体取舍，booking_timeline至少4步，packing_list和checklist各至少6项，trip_tips至少3项。'
            '说明与已选活动保持一致，不能再介绍已删除活动为既定安排。自驾旅行不写铁路购票要求。'
            'retained_activity_notes中的现有有效提醒、预约要求和费用边界应保留或准确融入正文，过时的钟点或与已选事实矛盾的旧说明需纠正。'
            '不要在贴士和正文复制精确钟点，时刻与预算表由程序按计算结果展示；不要输出字段名、代码或思维链。'
            '仅返回以下schema规定的完整JSON：'+str(without_provenance(Narrative.model_json_schema())))
        from .evolution import instructions
        instruction+=instructions('narrative')
        for revision in range(2):
            try:
                raw=await self.model.json(instruction,factor_context(data),max_tokens=24000)
                from .places import ground_advice_sources
                return ground_advice_sources(apply_narrative(plan,raw),evidence)
            except (ValidationError,ValueError) as error:
                if revision:raise ExecutionError('NARRATIVE_FORMAT_INVALID','planner') from error
                data['format_errors']=str(error)[:1500]
                instruction+=' 上次正文结构未通过format_errors检查，按原已选行程纠正正文结构，不修改行程事实。'
