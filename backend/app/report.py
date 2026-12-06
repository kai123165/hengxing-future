from datetime import datetime, timedelta, timezone
import math
import re
from .roadbook_timeline import MEALS, advice, build_timeline, has_schedule, local_time, without_clock as _without_clock

DOCUMENT_FORMAT_VERSION = 12

def cell(value):return str(value or '待确认').replace('|','／').replace('\n','；')
def table(headers,rows):
    return ['\n'.join(['| '+' | '.join(headers)+' |','| '+' | '.join('---' for _ in headers)+' |',*['| '+' | '.join(cell(v) for v in row)+' |' for row in rows]])]
def bullets(items):return ['- '+str(v) for v in items]
def advice_lines(items):return bullets(dict.fromkeys(filter(None, map(advice, items))))


def source_lines(evidence):
    names={'amap-official':'高德地图','amap-rental-lookup':'高德租车门店与接驳','railway-12306':'铁路查询','qweather-alerts':'和风天气预警'}
    providers={};records=[];notes=[]
    for index,source in enumerate(evidence,1):
        provider='、'.join(dict.fromkeys(names.get(name,name) for name in re.split(r'[,，;；、]+',source.provider) if name))
        stamp=source.queried_at
        try:stamp=datetime.fromisoformat(stamp).astimezone(timezone(timedelta(hours=8))).strftime('%Y-%m-%d %H:%M（北京时间）')
        except ValueError:pass
        group=providers.setdefault(provider,{'count':0,'stamps':[]})
        group['count']+=1;group['stamps'].append(stamp)
        record=f'- 来源 {index}：{provider}；查询时间 {stamp}；记录编号 `{source.id}`。'
        if source.url and source.url.startswith(('https://','http://')):record+=f' [核对来源]({source.url})'
        records.append(record)
        notes.extend(source.missing)
    lines=['### 数据来源']
    if not records:return lines+['本轮没有可展示的外部查询来源，相关信息仍需核实。']
    lines+=table(['来源','查询记录','最近查询时间'],[[provider,str(group['count'])+'条',max(group['stamps'])] for provider,group in providers.items()])
    lines+=['以上为查询时的信息快照；出行前请复查交通、天气、价格及资源可用情况。',
            f'<details>\n<summary>查看完整查询记录（{len(records)}条）</summary>',*records]
    if notes:lines+=['**查询说明（已合并重复项）**',*bullets(dict.fromkeys(notes))]
    return lines+['</details>']


def refresh_source_section(markdown,evidence):
    """Update the source appendix without rewriting a saved itinerary or its claims."""
    start=re.search(r'^### 查询来源与(?:可靠度|可信度)\s*$',markdown,re.M)
    if not start:return markdown
    following=re.search(r'^#{1,3} ',markdown[start.end():],re.M)
    end=start.end()+following.start() if following else len(markdown)
    return markdown[:start.start()]+'\n\n'.join(source_lines(evidence))+'\n\n'+markdown[end:]
def para_blocks(blocks):
    lines=[]
    for b in blocks:
        lines.append('### '+_without_clock(b.title))
        if note := advice(b.recommendation):lines.append(note)
        if note := advice(b.tradeoffs):lines.append('**取舍与适合人群：** '+note)
        if note := advice(b.price_note):lines.append('**费用与预订：** '+note)
    return lines

SIMPLE_LOGISTICS=re.compile(r'铁路|高铁|列车|车次|进站|候车|接驳|退房|取行李|寄存|入住|车站|往返|自驾|驾驶|驾车|高速|服务区|停车|加油|取车|还车|\b[GDZTKC]\d{2,}')


def _simple_activity_label(entry):
    activity=entry.activity
    title=entry.title
    if entry.kind in ('rail','driving','transfer','unverified_transport'):
        return entry.route or title
    meal=entry.kind in MEALS
    title=re.sub(r'^(?:早餐|午餐|晚餐|用餐)\s*[：:]?\s*','',title).strip(' ：:')
    location=_without_clock(activity.location)
    if meal and re.fullmatch(r'(?:顺路|就近)?(?:用餐|吃饭|就餐|用餐与休息)(?:与休息)?',title):
        return '在'+(location or '当日活动区域')+'就近用餐'
    if location and location not in title and not SIMPLE_LOGISTICS.search(location):
        return f'{title}（{location}）'
    return title or entry.title


def _number(value):
    try:return f'{float(value):g}'
    except (TypeError,ValueError):return ''


def _weather_by_day(evidence,req):
    from .weather_risk import city_key,forecast_rows
    rows={}
    for row in forecast_rows([e.model_dump(mode='json') if hasattr(e,'model_dump') else e for e in evidence]):
        if city_key(row.get('city'))!=city_key(req.weather_area) or not str(req.departure)<=row['date']<=str(req.returning):
            continue
        rows[row['date']]=row
    return rows


def _weather_text(row):
    if not row:return '天气待确认，出发前请再次查看最新预报。'
    day=_without_clock(row.get('dayweather')) or '待确认'
    night=_without_clock(row.get('nightweather')) or '待确认'
    low,high=_number(row.get('nighttemp')),_number(row.get('daytemp'))
    temperature=f'{low}～{high}℃' if low and high else '温度待确认'
    return f'白天{day}，夜间{night}；{temperature}。'


def _clothing_text(row):
    if not row:return '建议分层穿衣，备一件薄外套和雨具。'
    low,high=_number(row.get('nighttemp')),_number(row.get('daytemp'))
    minimum=float(low) if low else None
    maximum=float(high) if high else None
    if minimum is not None and minimum<5:clothes='厚羽绒服、保暖内层和防滑鞋'
    elif minimum is not None and minimum<12:clothes='毛衣或抓绒、厚外套和长裤'
    elif minimum is not None and minimum<18:clothes='长袖、薄羽绒或防风外套'
    elif minimum is not None and minimum<24:clothes='长袖和薄外套，便于随时增减'
    else:clothes='轻薄透气的夏装'
    conditions=str(row.get('dayweather',''))+str(row.get('nightweather',''))
    advice=[clothes]
    if re.search(r'雨|雪|冻',conditions):advice.append('带折叠伞或雨衣')
    if any(int(n)>=5 for n in re.findall(r'\d+',str(row.get('daypower',''))+' '+str(row.get('nightpower','')))):
        advice.append('外出加防风外套')
    if re.search(r'晴|云',conditions) and (maximum is None or maximum>=25):advice.append('准备防晒用品')
    if maximum is not None and maximum>=32:advice.append('注意补水')
    return '；'.join(advice)+'。'


def _weather_warning(report,day):
    risks=[r for r in report.get('weather',{}).get('risks',[]) if r.get('date')==str(day)]
    alerts=[a for a in report.get('weather',{}).get('alerts',[]) if a.get('date')==str(day)]
    hazards=list(dict.fromkeys(hazard for item in [*risks,*alerts] for hazard in item.get('hazards',[])))
    if not hazards:return ''
    level='high' if any(item.get('level')=='high' for item in [*risks,*alerts]) else 'caution'
    return '> **天气提醒：** 预计'+'、'.join(hazards)+('，优先室内活动并关注最新预警。' if level=='high' else '，外出注意防护，可准备室内备选。')


def _map_point(activity):
    if not activity.place_reference:return None
    try:
        lon,lat=(float(value) for value in activity.place_reference.point.split(','))
    except (AttributeError,TypeError,ValueError):return None
    if not math.isfinite(lon) or not math.isfinite(lat) or not -180<=lon<=180 or not -90<=lat<=90:return None
    return [lon,lat]


def _map_activity(entry,driving=None,rail=None):
    activity=entry.activity
    if entry.kind in MEALS:kind,label=entry.kind,MEALS[entry.kind]
    elif entry.kind in ('rail','driving','transfer','unverified_transport'):kind,label='transit','交通 / 接驳'
    elif entry.kind=='lodging':kind,label='lodging','住宿 / 休息'
    elif entry.kind=='appointment':kind,label='activity','固定安排'
    elif activity.weather_exposure=='indoor':kind,label='indoor','室内活动'
    elif activity.weather_exposure=='outdoor':kind,label='outdoor','户外活动'
    else:kind,label='activity','行程安排'
    reference=activity.place_reference
    candidates=[rail.to_station if rail and entry.continuing else '',reference.name if reference else '',activity.location,entry.title]
    name=next((_without_clock(value) for value in candidates if _without_clock(value)),'未命名地点')
    if driving:name=driving.origin+' → '+driving.destination
    tips=[*activity.practical_tips,*activity.weather_precautions]
    point=None if rail and entry.continuing else _map_point(activity)
    if driving:
        try:point=[float(v) for v in driving.destination_point.split(',')]
        except (AttributeError,TypeError,ValueError):pass
    notes=[entry.route,*entry.notes,*filter(None,map(advice,tips[:1]))]
    if driving:notes.append(f'地图约 {driving.distance_meters/1000:.1f} 公里，驾驶约 {math.ceil(driving.duration_seconds/60)} 分钟；不含休息和临时停留。')
    return dict(id=activity.id,name=name,title=entry.title,kind=kind,kind_label=label,
        start=activity.start.isoformat(),end=activity.end.isoformat(),time=entry.time,
        point=point,city=(reference.city if reference else activity.city) or (driving.origin if driving else ''),travel_mode=activity.travel_mode,
        transfer_minutes=activity.transfer_minutes,optional=activity.optional,destination_name=driving.destination if driving else None,
        note='。'.join(filter(None,notes)))


def _map_weather(report,row,day):
    risks=[item for item in report.get('weather',{}).get('risks',[]) if item.get('date')==str(day)]
    alerts=[item for item in report.get('weather',{}).get('alerts',[]) if item.get('date')==str(day)]
    hazards=list(dict.fromkeys(hazard for item in [*risks,*alerts] for hazard in item.get('hazards',[])))
    level='high' if any(item.get('level')=='high' for item in [*risks,*alerts]) else 'caution' if hazards else 'normal'
    return dict(available=bool(row),summary=_weather_text(row),clothing=_clothing_text(row),level=level,
        warning=('预计'+'、'.join(hazards)+('，优先室内活动并关注最新预警。' if level=='high' else '，外出注意防护，可准备室内备选。')) if hazards else '',
        queried_at=row.get('queried_at') if row else None)


def _daily_driving(plan,day):
    activities=[a for a in plan.activities if a.start.date()<=day<=a.end.date()]
    journeys=[j for j in plan.driving_journeys if j.recommended and any(
        a.driving_journey_id==j.id for a in activities)]
    local=[a for a in activities if not a.driving_journey_id and a.travel_mode=='driving' and not a.rail_segment_id]
    minutes=sum(math.ceil(j.duration_seconds/60) for j in journeys)+sum(a.transfer_minutes or 0 for a in local)
    return dict(distance_meters=sum(j.distance_meters for j in journeys),
        minutes=minutes,distance_complete=not local,time_complete=all(a.transfer_minutes is not None for a in local))


def build_map_data(plan,report,evidence):
    report=report or {}
    req=plan.requirements
    days=(req.returning-req.departure).days+1
    timeline=build_timeline(plan)
    driving_by_id={journey.id:journey for journey in plan.driving_journeys}
    rail_by_id={leg.id:leg for journey in plan.rail_journeys for leg in journey.segments}
    guides={guide.date:guide for guide in plan.daily_guides}
    forecasts=_weather_by_day(evidence,req)
    rows=[];points=[]
    for index in range(days):
        day=req.departure+timedelta(days=index)
        guide=guides.get(day)
        theme=_without_clock(guide.theme if guide else '当日行程') or '当日行程'
        if SIMPLE_LOGISTICS.search(theme) or re.search(r'\b[GDZTKC]\d+',theme):theme='当日行程'
        stops=[_map_activity(entry,driving_by_id.get(entry.activity.driving_journey_id),
                              rail_by_id.get(entry.activity.rail_segment_id)) for entry in timeline[day]]
        points.extend(stop['point'] for stop in stops if stop['point'])
        row=dict(index=index+1,date=str(day),theme=theme,stops=stops,weather=_map_weather(report,forecasts.get(str(day)),day))
        if req.transport_mode=='driving' and has_schedule(plan):row['driving']=_daily_driving(plan,day)
        rows.append(row)
    bounds=None
    if points:
        longitudes=[point[0] for point in points];latitudes=[point[1] for point in points]
        bounds=dict(min_lon=min(longitudes),max_lon=max(longitudes),min_lat=min(latitudes),max_lat=max(latitudes))
    return dict(version=1,title=f'{req.origin} → {req.destination}',destination=req.destination,
        transport_mode=req.transport_mode,departure=str(req.departure),returning=str(req.returning),days=rows,bounds=bounds,
        partial=bool(plan.time_skeleton.get('partial')) or not has_schedule(plan),
        disclaimer='按活动坐标显示相对位置；虚线仅表示当天行程顺序，不是实际道路或导航路线。')


def route_map_snapshot(data,evidence):
    """Recover missing map coordinates from this run's saved, unambiguous POIs."""
    from copy import deepcopy
    from .places import candidates,canonical
    result=deepcopy(data)
    if not result:return result
    if result.get('coordinate_system','gcj02')!='gcj02':return result
    catalog=candidates(evidence)
    for day in result.get('days',[]):
        for stop in day.get('stops',[]):
            if stop.get('point') is not None:continue
            city=(stop.get('city') or result.get('destination','')).removesuffix('市')
            matches=[row for row in catalog if canonical(row['name'])==canonical(stop.get('name',''))
                     and row['city'].removesuffix('市')==city]
            points={tuple(map(float,row['point'].split(','))) for row in matches}
            if len(points)!=1:continue
            stop['point']=list(next(iter(points)))
            stop['coordinate_evidence_ids']=list(dict.fromkeys(row['evidence_id'] for row in matches))
    result['coordinate_system']='gcj02'
    return result


def render_simple(plan,report,evidence,*,enforce_quality=True):
    from .quality import reconcile
    report=report or {}
    if enforce_quality:plan,_=reconcile(plan,evidence)
    req=plan.requirements
    days=(req.returning-req.departure).days+1
    timeline=build_timeline(plan)
    guides={guide.date:guide for guide in plan.daily_guides}
    forecasts=_weather_by_day(evidence,req)
    lines=[f'# {req.origin} → {req.destination} · {days}天简化版路书',
           f'{req.departure} — {req.returning} · 每天去哪、吃什么、怎么穿，一眼看懂。']
    from .itinerary_policy import early_return_notice
    if notice:=early_return_notice(plan,req):lines.append('> **实际游玩时间提醒：** '+notice)
    if plan.time_skeleton.get('partial') or not has_schedule(plan):
        lines.append('> **部分安排待落实**\n> 接驳尚未全部确认，以下只展示目前已安排的方向和活动。')
    for index in range(days):
        day=req.departure+timedelta(days=index)
        guide=guides.get(day)
        theme=_without_clock(guide.theme if guide else '当日行程') or '当日行程'
        if SIMPLE_LOGISTICS.search(theme) or re.search(r'\b[GDZTKC]\d+',theme):theme='当日行程'
        row=forecasts.get(str(day))
        day_lines=[f'## 第 {index+1} 天 · {day}｜{theme}','',f'**天气：** {_weather_text(row)}',f'**穿衣：** {_clothing_text(row)}']
        if warning:=_weather_warning(report,day):day_lines.extend(['',warning])
        day_lines.append('')
        entries=timeline[day]
        if not entries:day_lines.append('当天暂无已排定的活动。')
        for entry in entries:
            if entry.kind=='unverified_transport':
                day_lines.append('- 交通安排待核实，详见完整版。')
                continue
            label=MEALS.get(entry.kind)
            prefix=f'**{label}：** ' if label else ''
            route=f' · {entry.route}' if entry.route and entry.kind not in ('rail','driving','transfer') else ''
            suffix='。'+'；'.join(entry.notes) if entry.notes else ''
            day_lines.append(f'- **{entry.time}** · {prefix}{_simple_activity_label(entry)}{route}{suffix}')
        lines.append('\n'.join(day_lines))
    from .rental import report_lines as rental_lines
    lines.extend(rental_lines(plan,evidence))
    lines.extend(['---','天气来自本次已查询的目的地预报；预报可能变化，出发前请再次更新。更详细的出行信息请切换到完整版查看。'])
    return '\n\n'.join(lines)


def rail_sections(plan):
    from .railway import rail_options
    lines=[]
    if not plan.rail_journeys:
        note='；'.join(filter(None,map(advice,plan.rail_query_notes)))
        return ['> **乘车信息待补全**\n> '+(note or '此路书尚无可核实的结构化车次。请重新规划以查询目标日期的往返班次。')]
    for direction,label in [('outbound','去程'),('return','返程')]:
        journeys=[j for j in rail_options(plan.rail_journeys) if j.direction==direction]
        lines+=['### '+label+'具体车次']
        if not journeys:
            lines+=['> **乘车信息待补全**\n> '+label+'没有获得可核实的班次；请复查目标日期和车站，不以其他日期班次代替。']
            continue
        recommended=next((j for j in journeys if j.recommended),None)
        if recommended:
            details=[f'**{s.train_code}**，{local_time(s.departure):%Y-%m-%d %H:%M} 从{s.from_station}出发，'
                     f'{local_time(s.arrival):%Y-%m-%d %H:%M} 抵达{s.to_station}' for s in recommended.segments]
            note=advice(recommended.transfer_note)
            lines+=['> **乘车重点**\n> 建议'+label+'：'+'；换乘后乘 '.join(details)+'。'+(note+'。' if note else '')+'班次与席别以再次核对及成功购票为准。']
        else:
            lines+=['> **乘车信息待补全**\n> 本方向查到班次，但尚无同时满足人数、日期和规划换乘余量的建议方案。下列是候选信息，不代表可以直接购买。']
        rows=[]
        for i,j in enumerate(journeys):
            tag='建议班次' if j.recommended else f'备选 {i+1}'
            for n,s in enumerate(j.segments,1):
                fares='；'.join(('建议 ' if s.suggested_seat==seat.name else '')+f'{seat.name}：'+('票价待确认' if seat.price_cents is None else f'¥{seat.price_cents/100:,.2f}')+'，余票 '+seat.availability for seat in s.seats) or '席别、票价和余票未返回'
                start,end=local_time(s.departure),local_time(s.arrival)
                arrival=f'{end:%H:%M}'+(f'（{end:%m-%d} 到达）' if end.date()!=start.date() else '')
                rows.append([tag+f' · 第{n}段',s.train_code,f'{start:%Y-%m-%d}',s.from_station+' → '+s.to_station,f'{start:%H:%M} → '+arrival,s.duration,fares])
            note='；'.join(filter(None,map(advice,(j.transfer_note,j.availability_note))))
            if note:lines+=['- '+tag+'：'+note+'。']
        lines+=table(['方案 / 车段','车次','乘车日期','出发站 → 到达站','发车 → 到达','历时','席别 / 单人票价 / 余票'],rows)
        stamp=datetime.fromisoformat(journeys[0].queried_at).astimezone(timezone(timedelta(hours=8))).strftime('%Y-%m-%d %H:%M')
        lines+=['查询时间：'+stamp+'（北京时间）。余票数字为查询快照；“无”不是有票，“候补”不代表能够上车。']
    lines+=['### 铁路查询范围与待核实事项',*advice_lines(plan.rail_query_notes)]
    return lines


def refresh_rail_sections(markdown,plan):
    if plan.requirements.transport_mode!='rail' or not plan.rail_journeys:return markdown
    updated='\n\n'.join(rail_sections(plan))
    for label in ('去程','返程'):
        pattern=re.compile(r'^### '+label+r'具体车次\n[\s\S]*?(?=^#{1,3} |\Z)',re.M)
        section=pattern.search(updated)
        if section:markdown=pattern.sub(lambda match:section[0],markdown)
    return markdown

def render_pending_routes(plan, report):
    """Keep confirmed inputs and source facts when a complete schedule cannot be checked."""
    req=plan.requirements
    from .driving import driving_sections
    transport_title='已查往返自驾路线' if req.transport_mode=='driving' else '已查车次'
    transport_note='以下保留本次驾驶路线和费用记录。当天游览顺序和起止时刻需要在接驳核实后再排。' if req.transport_mode=='driving' else '以下保留本次车次和费用记录。当天游览顺序和起止时刻需要在接驳核实后再排。'
    lines=[f'# {req.origin} ↔ {req.destination} · 接驳待核实草案',
           f'{req.departure} — {req.returning} · {req.people} 人 · {req.rooms} 间房 · 预算 ¥{req.budget_cents/100:,.2f}',
           '> **仍需确认接驳**\n> '+transport_note,
           '## 待核实路段',
           *bullets([issue['detail'] for issue in report['issues'] if issue['code']=='SCHEDULE_DATA_MISSING']),
           '## '+transport_title,
           *(driving_sections(plan) if req.transport_mode=='driving' else rail_sections(plan)),
           '## 已核对的费用与待核实项',
           *table(['项目','全员小计','来源'],[[c.label,'待核实' if c.unit_cents is None else f'¥{c.unit_cents*c.quantity/100:,.2f}',
                {'real':'查询报价','estimate':'有依据的估算上限','unknown':'待核实'}.get(c.reliability,'待核实')] for c in plan.costs]),
           f'**已列金额小计 ¥{report["total_cents"]/100:,.2f}。** 待核实项目尚未计入，全程金额以核实后的安排为准。']
    return '\n\n'.join(lines)


def render(plan,report,evidence,*,enforce_quality=True):
    from .quality import reconcile
    if enforce_quality:plan,_=reconcile(plan,evidence)
    if plan.computation.get('engine') and plan.computation.get('status') not in ('FEASIBLE','OPTIMAL'):
        raise ValueError('不能把未求解成功的时间表发布为完整路书')
    from .journey_time import lodging_nights
    r=plan.requirements;days=(r.returning-r.departure).days+1;nights=lodging_nights(r,plan.rail_journeys)
    timeline=build_timeline(plan)
    guides={g.date:g for g in plan.daily_guides};dates=[r.departure+timedelta(days=i) for i in range(days)]
    lines=[f'# {r.origin} ↔ {r.destination} · {days}天{r.people}人旅行路书',f'{r.departure} — {r.returning} · {r.people} 人 · {r.rooms} 间房 × {nights} 晚 · 全程预算 ¥{r.budget_cents/100:,.0f}',
        f'**住宿基地：** {_without_clock(plan.base)}',
        '## 一、路线总览：每天一个方向']
    from .itinerary_policy import early_return_notice
    if notice:=early_return_notice(plan,r):lines.insert(2,'> **实际游玩时间提醒：** '+notice)
    if place:=r.destination_location:
        source='[景区官方到达方式]('+place.source+')' if place.source=='https://www.jiuzhai.com/intelligent-service/arrival-mode' else place.source
        lines.insert(2,f'**目的地：** {place.name}（{place.region}）。地点来源：{source}。')
    if report.get('budget_overrun'):
        over=max(0,-report['remaining_cents'])/100
        lines.insert(2,f'> **预算提醒**\n> 当前已列费用 ¥{report["total_cents"]/100:,.2f}，原预算 ¥{r.budget_cents/100:,.2f}，预计超出 **¥{over:,.2f}**。')
    if plan.time_skeleton:
        arrival=local_time(datetime.fromisoformat(plan.time_skeleton['arrival']))
        leaving=local_time(datetime.fromisoformat(plan.time_skeleton['leaving']))
        lines.insert(2,f'**目的地抵达与返程：** {arrival:%m-%d %H:%M} 抵达，{leaving:%m-%d %H:%M} 返程出发。酒店按实际 {nights} 晚核算。')
    if plan.time_skeleton.get('partial'):
        lines[0]+=' · 基础草案'
        lines.insert(2,'> **部分安排待落实**\n> 下列时间表仅列已完成排程的部分；酒店接驳和部分活动尚未落实，不能将此草案视为全程已确认。')
    rows=[]
    for i,d in enumerate(dates):
        g=guides.get(d);entries=timeline[d]
        rows.append([f'Day {i+1} · {d}',_without_clock(g.theme) if g else '当日行程',' → '.join(entry.title for entry in entries) or '暂无已排定的活动'])
    lines+=table(['日期','主题','核心安排'],rows)
    from .rental import report_lines as rental_lines
    lines.extend(rental_lines(plan,evidence))
    lines+=['## 二、天气策略与穿衣准备']
    if strategy:=advice(plan.weather_strategy):lines.append(strategy)
    weather=report.get('weather',{})
    if weather.get('risks') or weather.get('alerts'):
        rows=[]
        for risk in weather.get('risks',[]):rows.append([risk['date']+('白天' if risk['period']=='day' else '夜间'),'、'.join(risk['hazards']),'高风险' if risk['level']=='high' else '需调整','来自本次天气预报'])
        for alert in weather.get('alerts',[]):rows.append([alert['start']+' 至 '+(alert['end'] or '失效时间未提供'),alert['headline'],alert['severity'],alert['issuer']])
        lines+=['### 本次异常天气与调整依据',*table(['时间','天气信号','风险','来源'],rows)]
        for entries in timeline.values():
            for entry in entries:
                if entry.continuing:continue
                if tips:='；'.join(filter(None,map(advice,entry.activity.weather_precautions))):
                    lines+=['- '+entry.title+'：'+tips]
    if weather.get('missing_dates'):lines+=['天气待确认日期：'+'、'.join(weather['missing_dates'])+'。']
    if weather and weather.get('alert_status')!='checked':lines+=['官方天气预警未查询成功，当前风险检查依据已取得的预报。']
    elif weather and any(i['code']=='WEATHER_FUTURE_ALERTS_UNKNOWN' for i in weather.get('issues',[])):lines+=['已查询当前有效预警；未来日期的预警状态尚不能确认。']
    if weather.get('alerts'):lines+=weather.get('attributions',[])
    if plan.weather_options:lines+=table(['天气或体力信号','影响','调整方式','额外费用'],[list(map(advice,(w.signal,w.impact,w.adjustment,w.cost_impact))) for w in plan.weather_options])
    else:lines+=table(['情况','安排策略','费用说明'],[['降雨或路面湿滑','缩短海岸和坡路活动，优先休息或经核实的室内候选','替代门票、交通费用另行确认'],['大风或体感偏冷','减少海边停留，避免在未核实开放条件下上山','不要预先支付无法退改的项目']])
    lines+=['### 穿衣与随身物品',*advice_lines(plan.packing_list or ['随身携带有效身份证件及预订信息。','按预报准备防风外套、分层衣物和防滑鞋。','携带充电设备、饮水和个人常用物品。'])]
    for i,d in enumerate(dates):
        g=guides.get(d);entries=timeline[d]
        lines+=[f'## Day {i+1} · {d}｜'+(_without_clock(g.theme) if g else '当日安排')]
        if r.transport_mode=='driving':
            driving=_daily_driving(plan,d)
            hours,minutes=divmod(driving['minutes'],60)
            mileage=f'已知驾驶里程约 {driving["distance_meters"]/1000:.1f} 公里' if driving['distance_meters'] else '暂无已核实的城际里程'
            caveat='；市内里程需按实际接驳路线核实' if not driving['distance_complete'] else ''
            lines.append(f'**当日自驾：** 约 {hours} 小时 {minutes} 分钟；{mileage}{caveat}。实际路况、停车和临时停留另计。')
        rows=[]
        for entry in entries:
            a=entry.activity
            title=entry.title
            if a.location and a.location not in title and entry.kind not in ('rail','driving','transfer'):
                title+=f'（{_without_clock(a.location)}）'
            notes=[*entry.notes,advice(a.reservation),advice(a.cost_notes)]
            rows.append([entry.time,title,entry.route or '—','；'.join(filter(None,notes)) or '—'])
        if rows:lines+=table(['时间','安排与地点','路线与预计耗时','提醒'],rows)
        else:lines.append('当天暂无已排定的活动。')
        cutbacks=advice_lines(g.cutbacks if g else list(dict.fromkeys(e.activity.alternative for e in entries)))
        if cutbacks:lines+=['### 现场删减：晚到或累了怎么办',*cutbacks]
        rain=advice_lines(g.rain_plan if g else ['遇到不适合户外的天气，优先取消非必要海边或上山安排；室内候选要先核实开放与费用。'])
        if rain:lines+=['### 雨天 / 大风备选',*rain]
        tips=[*(g.practical_tips if g else []),*(t for e in entries for t in e.activity.practical_tips)]
        if tips:=advice_lines(dict.fromkeys(tips)):lines+=['### 当天贴士',*tips]
    lines+=['## 三、住在哪里：区域、交通与房间取舍',f'本次住宿口径为 **{r.rooms} 间 × {nights} 晚，共 {r.rooms*nights} 间夜**。地点信息不代表目标日期有房，必须核对独立房间数量、入住时间、税费与退改条款。']
    lines+=para_blocks(plan.stay_guide)
    references=plan.budget_preflight.get('hotel_references',[])
    if references:
        lines+=['### 高德酒店候选数据',
                *table(['酒店','参考起价','消费参考','评分'],[[row['location'],
                    '未返回' if row['lowest_price_cents'] is None else f'¥{row["lowest_price_cents"]/100:,.2f}起',
                    '未返回' if row['cost_reference_cents'] is None else f'¥{row["cost_reference_cents"]/100:,.2f}（计费单位需核实）',
                    row['rating'] or '未返回'] for row in references[:6]]),
                '以上为高德地点详情；参考起价、消费参考与所选日期的可订房价分别核对，未返回价格的酒店不填固定估价。']
    lines+=['### 住宿与用餐的补充说明',*advice_lines(plan.lodging_food)]
    if r.transport_mode=='driving':
        from .driving import driving_sections
        lines+=['## 四、往返自驾与当地出行',*driving_sections(plan),'### 车辆与驾驶核对','- 出发前检查轮胎、油量、灯光、雨刮、导航、证件和随车工具，按车辆要求安排保养。','- 每连续驾驶约2小时休息一次；不在疲劳、暴雨或能见度不足时强行赶路。','- 提前核对酒店和景区停车条件、实际出入口、限行规则；返程日预留退房、取行李、加油和缓冲。','- 油费、停车费及临时费用没有报价时不按零计算，过路费只采用地图明确返回的金额。']
    else:
        lines+=['## 四、往返铁路与市内交通']
        lines+=rail_sections(plan)
        lines+=['### 订票与接驳核对','- 往返分别核对出发站、到达站、日期、经停与换乘，不把站名相近当作同一车站。','- 查询不到直达或余票时，不据此编造可乘坐车次；可补查中转和同城其他车站，确认全段衔接后再订。','- 市区出发去车站前，按实际路况反推接驳、取行李、安检与候车时间；余量不足时先删除非必要游览。']
    lines+=['## 五、怎么吃：顺路用餐与消费取舍']
    lines+=para_blocks(plan.dining_guide)
    lines+=['- 点餐前确认菜单与总价，时价菜先问价；饮食禁忌优先于推荐口味。','- 用餐应就近衔接活动区域，避免为了某家店额外跨区赶路；营业、排队和人均消费需出发前复查。']
    lines+=['## 六、预算明细与取舍',f'预算为 **{r.people} 人合计 ¥{r.budget_cents/100:,.2f}**；住宿按 {r.rooms*nights} 间夜计算。']
    basis={'person':'人数 × 单程或单次','person_direction':'人数 × 往返方向','room_night':'房间 × 晚数','person_day':'人数 × 天数','total':'整项'};reliability={'real':'查询所得（仍需核对适用条件）','estimate':'规划估算','unknown':'待确认','simulated':'历史样例'}
    rows=[]
    ranges={(q['evidence_id'],q['label'],q['basis'],q['upper_unit_cents']):q for q in plan.budget_preflight.get('quotes',[]) if q['upper_unit_cents'] is not None}
    for c in plan.costs:
        row=next((q for ref in c.evidence_ids if (q:=ranges.get((ref,c.label,c.basis,c.unit_cents)))),None)
        unit='待确认' if c.unit_cents is None else f'¥{c.unit_cents/100:,.2f}'
        confidence=reliability[c.reliability]
        if row:
            unit=f'¥{row["unit_cents"]/100:,.2f}–{c.unit_cents/100:,.2f}'
            confidence='估算区间，按上限预留，依据为'+row['estimate_basis']
        rows.append([c.label,basis[c.basis],unit,c.quantity,'待确认' if c.unit_cents is None else f'¥{c.unit_cents*c.quantity/100:,.2f}',confidence])
    lines+=table(['类别','计费口径','单价','数量','小计','可靠度'],rows)
    unknown=sum(c.unit_cents is None for c in plan.costs)
    balance=(f'按已列费用计算，超出预算 ¥{-report["remaining_cents"]/100:,.2f}。' if report['remaining_cents']<0 else f'按已列费用计算，预算余量为 ¥{report["remaining_cents"]/100:,.2f}。')
    pricing=report.get('budget_sources')
    if pricing:
        quoted,estimated=pricing['quoted_cents']/100,pricing['estimated_cents']/100
        if quoted or any(c.reliability=='real' and c.unit_cents==0 for c in plan.costs):
            lines.append(f'**查询报价小计 ¥{quoted:,.2f}。**')
        if estimated:
            lines.append(f'**有依据的估算预留 ¥{estimated:,.2f}。** 按来源区间上限计算。')
        if pricing['unknown']:
            lines.append('**待核实金额** · '+'、'.join(pricing['unknown'])+'。这些费用暂未纳入小计，全程总价待确认。')
        if pricing['remainder_cap_cents']>=0:
            lines.append(f'**待核实及可选项目最多共用 ¥{pricing["remainder_cap_cents"]/100:,.2f}。**' if pricing['unknown'] else balance)
        else:
            lines.append(balance)
    else:
        lines+=[f'已列明金额小计：**¥{report["total_cents"]/100:,.2f}**。'+balance+(f'另有 **{unknown} 项费用未确认**，尚未计入小计。' if unknown else '')]
    allocation=plan.budget_preflight.get('allocation',{})
    unquoted=[item for item in allocation.get('items',[]) if not item['quoted'] and item['target_cents']]
    if unquoted:
        lines+=['### 尚未取得报价的开支控制目标',
                '下列金额用于找经济候选和控制开支，不是查询报价，未据此认定全程预算已经满足。',
                *table(['项目','全员控制目标'],[[item['label'],f'¥{item["target_cents"]/100:,.2f}'] for item in unquoted])]
    lines+=['### 怎样省、哪些地方值得升级',*advice_lines(plan.budget_advice or ['优先保留交通、住宿与必要预留；先删除可选门票及跨区绕行。','比较同一区域住宿的总价与退改规则，避免只比较每晚起价。','升级住宿或餐饮前，先核对未计入的费用是否会占用预算。'])]
    if plan.time_skeleton.get('partial'):
        lines+=['## 未放入执行时间表的事项',*bullets([row['title']+'：'+row['reason']
            for row in plan.time_skeleton.get('pending_actions',[])])]
    lines+=['## 七、预订时间线与出发前复查']
    bookings=[[advice(b.when) or '出发前复查',action,advice(b.reason)] for b in plan.booking_timeline if (action:=advice(b.action))]
    if bookings:lines+=table(['什么时候','要做什么','为什么'],bookings)
    elif r.transport_mode=='driving':lines+=table(['时间','复查事项','原因'],[[str(r.departure-timedelta(days=7))+' 起（如已临近则立即）','核对车辆状态、住宿停车和需预约项目','提前处理保养、房态和退改条款'],[str(r.departure-timedelta(days=2)),'复查天气、路线、限行与开放情况','必要时减少驾驶或户外安排'],[str(r.departure),'证件、行李、车辆检查与返程路线确认','预留加油、休息和停车时间']])
    else:lines+=table(['时间','复查事项','原因'],[[str(r.departure-timedelta(days=7))+' 起（如已临近则立即）','核对铁路预售范围、住宿和需预约项目','以各官方渠道实际开放预订时间为准'],[str(r.departure-timedelta(days=2)),'复查天气、交通衔接与开放情况','必要时删减户外安排'],[str(r.departure),'证件、行李、订单与返程确认','把候车和接驳缓冲留足']])
    lines+=['### 出发前清单',*['- [ ] '+v for v in filter(None,map(advice,plan.checklist))],'## 八、现场提醒与信息来源',*advice_lines(plan.trip_tips),'### 仍需核实的项目',*advice_lines(plan.unknowns)]
    lines+=source_lines(evidence)
    if plan.deferred_activities:lines+=['### 未放入本轮日程的可选点位','这些点位不计入当天必做安排，只有时间、开放和天气允许时再考虑。',*bullets([_without_clock(a.title) for a in plan.deferred_activities])]
    preference_notes=[i['detail'] for i in report.get('issues',[]) if i['code']=='PREFERENCE_REVIEW']
    if preference_notes:lines+=['### 行程节奏与偏好',*bullets(preference_notes)]
    timing=[i['detail'] for i in report.get('issues',[]) if i['code']=='SCHEDULE_FLEX']
    if timing:lines+=['### 可灵活调整的时间',*bullets(timing)]
    return '\n\n'.join(lines)
