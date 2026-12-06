"""Resolve actual intra-city legs after the supervisor chooses the itinerary."""
import json
import math
import re
import asyncio
from datetime import timedelta
from .adapters import tool_catalog, validate_calls
from .contracts import Evidence
from .store import uid, now
from .timing import STATION_ENTRY, STATION_TRANSFER, movable_logistics, station_key, temporal_anchor, align_rail_waits


def unpack(result):
    if result.structuredContent:
        return result.structuredContent
    for block in result.content:
        if getattr(block,'type',None)=='text':
            try:return json.loads(block.text)
            except ValueError:continue
    return {}


def find_values(value, key):
    if isinstance(value,dict):
        if key in value:yield value[key]
        for v in value.values():yield from find_values(v,key)
    elif isinstance(value,list):
        for v in value:yield from find_values(v,key)


def geocode_point(value, city):
    """A road/city centroid or multiple matches cannot identify a specific venue."""
    records=[]
    def visit(item):
        if isinstance(item,dict):
            if isinstance(item.get('location'),str) and ',' in item['location']:records.append(item)
            for child in item.values():visit(child)
        elif isinstance(item,list):
            for child in item:visit(child)
    visit(value)
    precise=[]
    for item in records:
        if item.get('level') not in ('兴趣点','POI','门牌号','单元号','建筑物','楼栋','门址'):continue
        actual=item.get('city') or item.get('province')
        if isinstance(actual,str) and actual.removesuffix('市')!=city.removesuffix('市'):continue
        try:
            lon,lat=map(float,item['location'].split(','))
            if not (-180<=lon<=180 and -90<=lat<=90):continue
        except (ValueError,TypeError):continue
        precise.append(item['location'])
    points=set(precise)
    return next(iter(points)) if len(points)==1 else None


def route_minutes(value):
    route=value.get('route',value) if isinstance(value,dict) else {}
    if not isinstance(route,dict):return None
    candidates=route.get('paths') or route.get('transits') or [route]
    if not isinstance(candidates,list):return None
    for row in candidates:
        if not isinstance(row,dict):continue
        cost=row.get('cost')
        raw=row.get('duration') or (cost.get('duration') if isinstance(cost,dict) else None)
        try:
            seconds=float(raw)
        except (TypeError,ValueError):
            continue
        if math.isfinite(seconds) and seconds>0:return math.ceil(seconds/60)
    return None


def canonicalize_stations(plan):
    stations={station_key(name) for j in plan.rail_journeys for s in j.segments for name in (s.from_station,s.to_station)}
    for activity in plan.activities:
        for field in ('location','origin_location','destination_location'):
            place=getattr(activity,field)
            name=station_key(place)
            if name in stations and (place.endswith('站') or activity.rail_segment_id or movable_logistics(activity)):
                setattr(activity,field,name+'站')
    return stations


def align_rail_transfers(plan):
    legs={s.id:s for j in plan.rail_journeys for s in j.segments}
    ordered=sorted(plan.activities,key=lambda a:a.start)
    for index,a in enumerate(ordered):
        leg=legs.get(a.rail_segment_id)
        if leg and index:
            before=ordered[index-1];prior=legs.get(before.rail_segment_id)
            if (prior and station_key(prior.to_station)==station_key(leg.from_station)) or station_key(before.location)==station_key(leg.from_station):
                a.transfer_minutes=0
                accounted=max(0,(before.end-before.start).total_seconds()/60-(before.transfer_minutes or 0)) if STATION_ENTRY.search(before.title) else 0
                a.buffer_minutes=max(0,20-int(accounted)) if not prior else 0
                a.transportation='前项已到站，进站和候车按至少20分钟预留规划。' if a.buffer_minutes else '前项已包含同站候车或换乘；列车时刻按真实查询保留。'
        if leg or not re.search('站内换乘|换乘等待|候车|中转等待',a.title):continue
        prior=next((legs[x.rail_segment_id] for x in reversed(ordered[:index]) if x.rail_segment_id in legs),None)
        onward=next((legs[x.rail_segment_id] for x in ordered[index+1:] if x.rail_segment_id in legs),None)
        if prior and onward and prior.to_station==onward.from_station and prior.arrival<=a.start<a.end<=onward.departure:
            a.location=prior.to_station;a.transfer_minutes=0;a.buffer_minutes=0;a.includes_transfer=True
            a.transportation='同站换乘等待，已列在本时间块内，无需额外市内接驳。'


def align_local_transfers(plan):
    """Match explicit transfer blocks to their arrival place, not departure place."""
    ordered=sorted(plan.activities,key=lambda a:a.start)
    for index,a in enumerate(ordered):
        if temporal_anchor(a):continue
        explicit=bool(STATION_TRANSFER.search(a.title) or re.search(r'^(?:步行|打车|乘车|乘地铁|地铁|乘公交|出站|返回酒店取行李|酒店打车)|出站.*(?:打车|乘车|前往酒店)|(?:地铁|公交)接驳',a.title))
        if not explicit:continue
        a.includes_transfer=True
        old_mode,old_place=a.travel_mode,a.location
        if re.search('打车|出租车',a.title) and not re.search('不打车|不乘出租',a.title):a.travel_mode='driving'
        elif re.search('地铁|公交',a.title):a.travel_mode='transit'
        if index+1<len(ordered):
            after=ordered[index+1]
            if (a.start.date()==after.start.date() and a.end<=after.start and after.location
                and re.search('前往酒店|返回酒店|抵达酒店|到酒店',a.title)
                and re.search('酒店|住宿|客房',after.title)
                and not re.search('前往|打车|出站|乘车|乘地铁',after.title)):
                a.location=after.location;a.city=after.city or a.city
        if old_mode!=a.travel_mode or old_place!=a.location:
            a.transfer_minutes=None;a.transfer_reliability='unknown'
            a.transportation='按本项实际交通方式与抵达地点重新核对接驳。'


class RouteQueries:
    """Shared authorized map queries/cache for adjacent legs and candidate matrix."""
    def __init__(self, plan, configs, gateway, emit, cache):
        self.configs,self.gateway,self.emit,self.cache=configs,gateway,emit,cache
        self.catalog=tool_catalog('traffic',configs)
        self.allowed={t['name'] for t in self.catalog if t['service']=='amap-official'}
        self.rail_stations=canonicalize_stations(plan)
        self.points={(a.place_reference.city.removesuffix('市'),a.place_reference.name):a.place_reference.point
                     for a in plan.activities if a.place_reference and a.place_reference.name==a.location}
        self.evidence=[]
        self.query_locks={}

    async def query(self,name,args):
        cache,catalog,evidence=self.cache,self.catalog,self.evidence
        key=json.dumps([name,args],sort_keys=True,ensure_ascii=False)
        async with self.query_locks.setdefault(key,asyncio.Lock()):
            if key not in cache:
                call={'service':'amap-official','name':name,'arguments':args}
                validate_calls({'calls':[call]},catalog)
                from .errors import describe
                for attempt in range(3):
                    try:
                        raw=await self.gateway.call(self.configs,call,self.emit,'traffic')
                        ev=Evidence(id=uid(),source_type='real',provider='amap-official',queried_at=now(),
                            values={'tool':name,'arguments':args,'result':raw.model_dump(mode='json')},
                            missing=['地图为查询时路线估计，实际出行路况可能变化。'])
                        cache[key]=(unpack(raw),ev)
                        break
                    except Exception as exc:
                        code=describe(exc).get('code')
                        # Amap throttles bursts; a short backoff recovers the leg instead
                        # of silently losing it and collapsing the visit circuit.
                        if code in ('TOOL_RATE_LIMIT','TOOL_CONNECTION_FAILED','EXECUTION_TIMEOUT') and attempt<2:
                            await asyncio.sleep(1.0+attempt)
                            continue
                        cache[key]=({},None)
                        self.emit('tool.failed','traffic','running','此段地图路线未返回，保留明确标注的规划估算',tool=name,error_code=code)
                        break
        value,ev=cache[key]
        if ev and all(e.id!=ev.id for e in evidence):evidence.append(ev)
        return value,ev
    async def point(self,city,place):
        city=city.removesuffix('市')
        if (city.removesuffix('市'),place) in self.points:return self.points[city.removesuffix('市'),place]
        if re.search(r'[/／、]|一带|任选|附近',place):return None
        value,_=await self.query('maps_geo',{'address':place,'city':city})
        resolved=geocode_point(value,city)
        if resolved or 'maps_text_search' not in self.allowed:return resolved
        value,_=await self.query('maps_text_search',{'keywords':place,'city':city})
        matches=[{**row,'level':'兴趣点','city':row.get('cityname') or row.get('city')}
            for key in ('pois','results') for rows in find_values(value,key) if isinstance(rows,list)
            for row in rows if isinstance(row,dict) and isinstance(row.get('name'),str) and station_key(row['name'])==station_key(place)]
        # A landmark can share its name with a road/metro entrance. Prefer exact
        # venue categories, then use POI details when text search omits coordinates.
        venues=[row for row in matches if not str(row.get('typecode') or '').startswith(('15','18','19'))]
        candidates=venues or matches
        resolved=geocode_point(candidates,city)
        if resolved or 'maps_search_detail' not in self.allowed:return resolved
        ids=list(dict.fromkeys(row.get('id') for row in candidates if isinstance(row.get('id'),str)))
        if not ids:return None
        from .opening_hours import _records
        rows=[]
        for identifier in ids[:3]:
            detail,_=await self.query('maps_search_detail',{'id':identifier})
            rows.extend({**row,'level':'兴趣点','city':row.get('cityname') or row.get('city') or city}
                        for row in _records(detail) if row.get('id')==identifier)
        return geocode_point(rows,city)


async def enrich(plan, configs, gateway, emit, cache, *, parallelism=3):
    align_rail_waits(plan)
    rail_stations=canonicalize_stations(plan)
    prior_route_ids={ev.id for _,ev in cache.values() if ev and ev.values.get('tool','').startswith('maps_direction_')}
    align_local_transfers(plan)
    align_rail_transfers(plan)
    client=RouteQueries(plan,configs,gateway,emit,cache)
    allowed,evidence,query,point=client.allowed,client.evidence,client.query,client.point
    legs={s.id:s for j in plan.rail_journeys for s in j.segments}
    previous=None;alternative_legs=0
    connections=[]
    for activity in sorted(plan.activities,key=lambda a:a.start):
        if activity.rail_segment_id or activity.driving_journey_id:
            if activity.driving_journey_id:
                leg=next((item for item in plan.driving_journeys if item.id==activity.driving_journey_id),None)
                if leg:previous=(activity.end.date(),'',leg.destination,activity.id)
            elif activity.rail_segment_id:
                leg=legs.get(activity.rail_segment_id)
                if leg:previous=(activity.end.date(),'',station_key(leg.to_station)+'站',activity.id)
            continue
        location=plan.requirements.destination_location
        city=activity.city or (location.city if location else plan.requirements.destination)
        if location and city==location.district:city=location.city
        if not activity.location:
            continue
        if previous and previous[0]==activity.start.date() and (not previous[1] or previous[1]==city):
            connections.append((activity,previous,city))
        previous=(activity.end.date(),city,activity.location,activity.id)

    async def lookup(connection):
        activity,previous,city=connection
        source,target=previous[2],activity.location
        if source==target or 'maps_geo' not in allowed:
            return None,None,{},None
        origin,dest=await asyncio.gather(point(city,source),point(city,target))
        mode=activity.travel_mode
        if plan.requirements.transport_mode=='driving' and mode!='walking':
            mode='driving'
        name='maps_direction_'+('transit_integrated' if mode=='transit' else mode)
        if not origin or not dest or name not in allowed:
            return origin,dest,{},None
        args={'origin':origin,'destination':dest}
        if mode=='transit':args.update(city=city,cityd=city)
        value,ev=await query(name,args)
        return origin,dest,value,ev

    from .planning_runtime import ordered_parallel
    results=await ordered_parallel(connections,lookup,parallelism)
    for (activity,previous,city),(origin,dest,value,ev) in zip(connections,results):
        source=previous[2];target=activity.location
        if activity.origin_location and (activity.origin_location!=source or activity.destination_location!=target):
            activity.transfer_minutes=None;activity.transfer_reliability='unknown'
        activity.origin_location=source;activity.destination_location=target;activity.transfer_predecessor_id=previous[3]
        if source==target:
            activity.transfer_minutes=0
            is_verified_station=target.endswith('站') and station_key(target) in rail_stations
            activity.transfer_reliability='real' if is_verified_station else 'estimate'
            activity.evidence_ids=[ref for ref in activity.evidence_ids if ref not in prior_route_ids]
            if is_verified_station:
                refs=[j.evidence_id for j in plan.rail_journeys
                    if any(station_key(target) in (station_key(s.from_station),station_key(s.to_station)) for s in j.segments)]
                activity.evidence_ids=list(dict.fromkeys([*activity.evidence_ids,*refs]))
            activity.transportation='同一地点内活动，无需额外接驳；进站和候车时间另按该活动计算。'
        elif 'maps_geo' in allowed:
            if origin and dest:
                mode=activity.travel_mode
                if plan.requirements.transport_mode=='driving':mode='driving' if mode!='walking' else 'walking'
                name='maps_direction_'+('transit_integrated' if mode=='transit' else mode)
                if name in allowed:
                    args={'origin':origin,'destination':dest}
                    if mode=='transit':args.update(city=city,cityd=city)
                    minutes=route_minutes(value)
                    if minutes is None and activity.transfer_reliability=='real':
                        activity.transfer_minutes=None;activity.transfer_reliability='unknown'
                        activity.transportation=f'{source} → {target}：未取得完整路线耗时，接驳待核对。'
                    if minutes is not None:
                        activity.transfer_minutes=minutes;activity.transfer_reliability='real'
                        activity.transportation=f'{source} → {target}；'+{'walking':'步行','driving':'驾车/出租车','transit':'公共交通'}[mode]+f'约 {minutes} 分钟（高德路线估计）；另留 {activity.buffer_minutes} 分钟缓冲。'
                        activity.evidence_ids=list(dict.fromkeys([*activity.evidence_ids,ev.id]))
                        capacity=(activity.end-activity.start).total_seconds()/60-(0 if activity.includes_transfer else 15)
                        if (minutes>capacity or mode=='walking' and minutes>30) and alternative_legs<4:
                            alternative_legs+=1;options=[]
                            for alternative in (('driving','walking') if plan.requirements.transport_mode=='driving' else ('driving','transit')):
                                alt_name='maps_direction_'+('transit_integrated' if alternative=='transit' else alternative)
                                if alternative==mode or alt_name not in allowed:continue
                                alt_args={'origin':origin,'destination':dest}
                                if alternative=='transit':alt_args.update(city=city,cityd=city)
                                alt_value,alt_ev=await query(alt_name,alt_args)
                                alt_minutes=route_minutes(alt_value)
                                if alt_ev and alt_minutes is not None:options.append({'travel_mode':alternative,'minutes':alt_minutes,'evidence_id':alt_ev.id,'fare_status':'unknown'})
                            if options:
                                observation=Evidence(id=uid(),source_type='real',provider='amap-official',queried_at=now(),values={'route_alternatives':{'activity_id':activity.id,'from':source,'to':target,'origin_point':origin,'destination_point':dest,'current_mode':mode,'current_minutes':minutes,'current_evidence_id':ev.id,'available_minutes':capacity,'options':options}},missing=['替代交通费用需重新估算或查询，不能视为免费；不能忽略用户硬约束。'])
                                evidence.append(observation)
                                emit('repair.alternatives_found','traffic','success','原接驳过长，已查询其他交通方式供小序选择',activity_id=activity.id,preflight_evidence_id=observation.id)
            else:
                note=f'{source} → {target}：地点匹配不明确，接驳耗时需在确定具体地点后核对。'
                if activity.transfer_reliability=='real':
                    activity.transfer_minutes=None;activity.transfer_reliability='unknown'
                activity.transportation=note+('原接驳时间仅为规划估算。' if activity.transfer_minutes is not None else '')
                plan.unknowns=list(dict.fromkeys([*plan.unknowns,note]))
                emit('route.location_unresolved','traffic','running','地点尚不明确，未采用道路或城市中心点计算接驳',activity_id=activity.id)
    align_rail_transfers(plan)
    return evidence


async def travel_matrix(plan, configs, gateway, emit, cache, *, max_pairs=80):
    """Query directed candidate legs BEFORE choosing a new order.

    A missing pair remains unavailable, and never inherits another leg's duration.
    The bound limits external calls; an incomplete matrix is reported to the agent.
    """
    import asyncio
    from .planning_solver import TravelArc
    client=RouteQueries(plan,configs,gateway,emit,cache)
    if 'maps_geo' not in client.allowed:return [],[]
    legs={s.id:s for j in plan.rail_journeys for s in j.segments}
    location=plan.requirements.destination_location
    default_city=location.city if location else plan.requirements.destination
    def place(a,exit=False):
        if a.driving_journey_id:
            journey=next((j for j in plan.driving_journeys if j.id==a.driving_journey_id),None)
            if journey:return (journey.destination if exit else journey.origin),''
        if a.rail_segment_id in legs:
            leg=legs[a.rail_segment_id]
            station=station_key(leg.to_station if exit else leg.from_station)
            city=next((name for name in (plan.requirements.origin,default_city) if station.startswith(name.removesuffix('市'))),'')
            return station+'站',city.removesuffix('市')
        city=a.city or default_city
        if location and city==location.district:city=location.city
        return a.location,city.removesuffix('市')
    ordered=sorted(plan.activities,key=lambda a:a.start)
    from .journey_time import bounds
    from .planning_solver import _service_duration
    anchors=[a for a in ordered if temporal_anchor(a)]
    ranges={}
    for activity in ordered:
        windows=[(activity.start,activity.end)] if temporal_anchor(activity) else bounds(activity,plan.requirements,plan.rail_journeys,plan.driving_journeys) if plan.time_skeleton else [(activity.start,activity.end)]
        if windows:
            minimum=_service_duration(activity)[0]
            earliest=min(start for start,end in windows)
            latest=max(end for start,end in windows)
            ranges[activity.id]=(earliest,latest,earliest+timedelta(minutes=minimum),latest-timedelta(minutes=minimum))
    pairs=[];result=[]
    for i,before in enumerate(ordered):
        for j,after in enumerate(ordered):
            if i==j:continue
            if not plan.time_skeleton and before.start.date()!=after.start.date() and before.end.date()!=after.start.date():continue
            if before.rail_segment_id and after.rail_segment_id and before.end>after.start:continue
            if plan.time_skeleton:
                first=ranges.get(before.id);second=ranges.get(after.id)
                if first is None or second is None or first[2]>second[3]:continue
                if any(anchor.id not in (before.id,after.id) and first[1]<=anchor.start and anchor.end<=second[0] for anchor in anchors):continue
            origin,city_from=place(before,True);destination,city_to=place(after)
            if not origin or not destination or city_from and city_to and city_from!=city_to:continue
            city=city_to or city_from or default_city
            if origin==destination:
                result.append(TravelArc(before.id,after.id,0,'estimate',(),after.travel_mode,origin,destination))
            else:
                critical=bool(before.rail_segment_id or after.rail_segment_id or
                              movable_logistics(before) or movable_logistics(after))
                pairs.append((abs(i-j)+(0 if critical or not plan.time_skeleton else 1000),before,after,origin,destination,city))
    pairs.sort(key=lambda row:row[0])
    eligible=len(pairs)
    from .planning_runtime import ordered_parallel
    locations=list(dict.fromkeys((city,name) for _,_,_,origin,destination,city in pairs
                                 for name in (origin,destination)))
    coordinate_slots=asyncio.Semaphore(3)
    async def locate(item):
        city,name=item
        async with coordinate_slots:return await client.point(city,name)
    points=dict(zip(locations,await ordered_parallel(locations,locate)))
    # Endpoints the map cannot pin to a venue are dropped before spending the
    # query cap. Keeping them would let one ambiguous name starve every pair
    # that could actually be verified.
    pairs=[row for row in pairs if points.get((row[5],row[3])) and points.get((row[5],row[4]))]
    skipped=eligible-len(pairs)
    if not pairs:
        emit('schedule.matrix_completed','planner','success','候选地点均未能定位，路段保持不可用',
             verified_pairs=0,candidate_pairs=eligible,skipped_unresolved=skipped)
        return result,client.evidence
    # The solver may reorder, but it can only keep a visit when a full path through
    # the day's candidates exists. Reserve the planner's own cycle first so a
    # truncated matrix can never strand every optional visit behind a missing arc.
    backbone=[];seen=set()
    by_pair={(row[1].id,row[2].id):row for row in pairs}
    links=list(zip(ordered,ordered[1:]))
    for before,after in links:
        key=(before.id,after.id)
        row=by_pair.get(key)
        if row and key not in seen:backbone.append(row);seen.add(key)
    for before,after in links:
        key=(after.id,before.id)
        row=by_pair.get(key)
        if row and key not in seen:backbone.append(row);seen.add(key)
    reserved=[]
    def reserve_rank(row):
        before,after=row[1],row[2]
        return (abs((before.start.date()-after.start.date()).days),row[0]%1000)
    choices={activity.id:[sorted((row for row in pairs if row[index].id==activity.id),key=reserve_rank)[:3]
                        for index in (1,2)] for activity in ordered}
    for depth in range(3):
        for activity in ordered:
            for options in choices[activity.id]:
                if depth>=len(options):continue
                row=options[depth];key=(row[1].id,row[2].id)
                if key not in seen:reserved.append(row);seen.add(key)
    pairs=(backbone+reserved+[row for row in pairs if (row[1].id,row[2].id) not in seen])[:max_pairs]
    emit('schedule.matrix_started','planner','running',f'核对 {len(pairs)} 段候选地点间路线，再确定活动顺序',
         candidate_pairs=eligible,skipped_unresolved=skipped,query_pair_limit=max_pairs)
    async def route(row):
        _,before,after,origin,destination,city=row
        source=points.get((city,origin));target=points.get((city,destination))
        if not source or not target:return None
        mode=after.travel_mode
        if plan.requirements.transport_mode=='driving':mode='driving' if mode!='walking' else 'walking'
        name='maps_direction_'+('transit_integrated' if mode=='transit' else mode)
        if name not in client.allowed:return None
        args={'origin':source,'destination':target}
        if mode=='transit':args.update(city=city,cityd=city)
        value,ev=await client.query(name,args)
        minutes=route_minutes(value)
        if minutes is None or ev is None:return None
        options=[TravelArc(before.id,after.id,minutes,'real',(ev.id,),mode,origin,destination)]
        rules=' '.join([*plan.requirements.preferences,*plan.requirements.hard_constraints])
        walking_only=bool(re.search(r'全程步行|只(?:能|想)?步行|徒步|不坐车|不乘车',rules))
        if mode=='walking' and minutes>45 and not walking_only:
            for alternative in ('transit','driving'):
                if alternative=='driving' and re.search(r'不打车|不坐出租|不乘出租|只乘公交|全程公共交通',rules):continue
                alt_name='maps_direction_'+('transit_integrated' if alternative=='transit' else alternative)
                if alt_name not in client.allowed:continue
                alt_args={'origin':source,'destination':target}
                if alternative=='transit':alt_args.update(city=city,cityd=city)
                alt_value,alt_ev=await client.query(alt_name,alt_args)
                alt_minutes=route_minutes(alt_value)
                if alt_ev is not None and alt_minutes is not None:
                    options.append(TravelArc(before.id,after.id,alt_minutes,'real',(alt_ev.id,),alternative,origin,destination))
        return min(options,key=lambda arc:arc.minutes)
    completed=0
    async def measured_route(row):
        nonlocal completed
        arc=await route(row)
        completed+=1
        if completed%12==0 or completed==len(pairs):
            emit('schedule.matrix_progress','planner','running',f'已核对 {completed}/{len(pairs)} 段候选路线')
        return arc
    result.extend(arc for arc in await ordered_parallel(pairs,measured_route) if arc)
    emit('schedule.matrix_completed','planner','success','候选路线查询结束，缺失路段保留为不可用，不按0分钟计算',
         verified_pairs=sum(a.reliability=='real' for a in result),candidate_pairs=eligible,
         skipped_unresolved=skipped,truncated=eligible>max_pairs)
    return result,client.evidence
