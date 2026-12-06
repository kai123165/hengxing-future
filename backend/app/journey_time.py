"""Source-derived trip windows and repairable suggestions around fixed trains."""
import math
import re
from datetime import datetime, time, timedelta, timezone

from .contracts import Activity

TZ=timezone(timedelta(hours=8))


def round_trip(journeys):
    chosen={}
    for journey in journeys:
        if journey.recommended:
            if journey.direction in chosen:return None
            chosen[journey.direction]=journey
    if set(chosen)!={'outbound','return'} or not all(j.segments for j in chosen.values()):return None
    if chosen['outbound'].segments[-1].arrival>=chosen['return'].segments[0].departure:return None
    return chosen['outbound'],chosen['return']


def lodging_nights(req,journeys=()):
    pair=round_trip(journeys)
    if not pair or any(re.search(r'已订|已预订|已付款|固定住宿|必须住.*晚|连住.*晚',s)
                       for s in req.hard_constraints):return (req.returning-req.departure).days
    arrival,leaving=pair[0].segments[-1].arrival,pair[1].segments[0].departure
    return max(0,(leaving.date()-arrival.date()).days)


def skeleton(req,journeys):
    pair=round_trip(journeys)
    if not pair:return {}
    outbound,returning=pair
    arrival=outbound.segments[-1].arrival
    leaving=returning.segments[0].departure
    windows=[]
    for i in range((req.returning-req.departure).days+1):
        day=req.departure+timedelta(days=i)
        start=max(datetime.combine(day,time(7),TZ),arrival)
        end=min(datetime.combine(day,time(22),TZ),leaving-timedelta(minutes=20))
        if end>start:windows.append({'date':str(day),'start':start.isoformat(),'end':end.isoformat(),
                                     'minutes':int((end-start).total_seconds()/60)})
    return {'version':1,'arrival':arrival.isoformat(),'leaving':leaving.isoformat(),
            'windows':windows,'lodging_nights':lodging_nights(req,journeys),
            'rail_ids':[s.id for j in pair for s in j.segments],
            'policy':'continuous_timeline','changes':[],'pending_actions':[]}


def driving_round_trip(journeys):
    chosen = {}
    for journey in journeys:
        if journey.recommended:
            if journey.direction in chosen: return None
            chosen[journey.direction] = journey
    return (chosen['outbound'], chosen['return']) if set(chosen) == {'outbound', 'return'} else None


def driving_rest_minutes(journey):
    return 30 if journey.duration_seconds > 2 * 3600 else 15


def driving_total_minutes(journey):
    """Use one conservative integer duration for both endpoints and solver intervals."""
    return math.ceil(journey.duration_seconds / 60) + driving_rest_minutes(journey)


def driving_skeleton(req, journeys):
    pair = driving_round_trip(journeys)
    if not pair: return {}
    outbound, returning = pair
    departure = datetime.combine(req.departure, time(8), TZ)
    arrival = departure + timedelta(minutes=driving_total_minutes(outbound))
    target_arrival = datetime.combine(req.returning, time(21), TZ)
    leaving = target_arrival - timedelta(minutes=driving_total_minutes(returning))
    windows = []
    for index in range((req.returning - req.departure).days + 1):
        day = req.departure + timedelta(days=index)
        start = max(datetime.combine(day, time(7), TZ), arrival)
        end = min(datetime.combine(day, time(22), TZ), leaving - timedelta(minutes=20))
        if end > start: windows.append({'date': str(day), 'start': start.isoformat(), 'end': end.isoformat(),
                                        'minutes': int((end - start).total_seconds() / 60)})
    return {'version': 1, 'mode': 'driving', 'arrival': arrival.isoformat(), 'leaving': leaving.isoformat(),
            'outbound_departure': departure.isoformat(), 'return_arrival': target_arrival.isoformat(),
            'windows': windows, 'lodging_nights': lodging_nights(req),
            'driving_ids': [outbound.id, returning.id], 'policy': 'continuous_timeline', 'changes': [], 'pending_actions': []}


def normalize_driving(plan, req):
    from .timing import movable_logistics,confirmed_appointment
    result = mainline_activities(plan.model_copy(deep=True), req)
    info = driving_skeleton(req, result.driving_journeys)
    if not info:
        result.time_skeleton = {}
        return result
    old_info = result.time_skeleton
    result.time_skeleton = info
    if old_info.get('partial'):
        result.time_skeleton.update(partial=True, pending_actions=old_info.get('pending_actions', []))
    pair = driving_round_trip(result.driving_journeys)
    journeys = {journey.id: journey for journey in pair}
    changes, seen, activities = [], set(), []
    for activity in result.activities:
        if activity.rail_segment_id:
            changes.append({'id':activity.id,'action':'remove_rail_from_driving_plan'});continue
        journey = journeys.get(activity.driving_journey_id)
        if journey:
            if journey.id in seen:
                changes.append({'id': activity.id, 'action': 'remove_duplicate_drive'}); continue
            seen.add(journey.id)
            start, end = driving_activity_times(journey, info)
            activity.start, activity.end = start, end
            activity.location = journey.origin
            activity.origin_location, activity.destination_location = journey.origin, journey.destination
            activity.optional = False
            activity.fixed_time = False
            activity.includes_transfer = False
            activity.min_duration_minutes = None
            activity.transfer_minutes = None
            activity.buffer_minutes = 0
            activity.travel_mode = 'driving'
            activity.weather_exposure = 'transit'
            activity.evidence_ids = list(dict.fromkeys([*activity.evidence_ids, journey.evidence_id]))
            activity.transportation = f'{journey.origin} → {journey.destination} 自驾，约 {journey.duration_seconds / 3600:.1f} 小时；地图路线估计，不含休息与临时停留。'
            activity.practical_tips = list(dict.fromkeys([*activity.practical_tips,
                '出发前检查轮胎、油量、导航和证件；每连续驾驶约2小时安排休息。',
                '核对实际起终点、限行、停车与最新路况，不按城市中心点直接出门。']))
        else:
            if not user_booking(activity, req):
                activity.fixed_time = False
                if confirmed_appointment(activity): activity.reservation = '尚未取得用户确认的预约，开放及可订时段需核实。'
            if not protected(activity, req): activity.optional = not movable_logistics(activity) and not bool(re.search(r'办理入住|酒店入住|入住酒店', activity.title))
        activities.append(activity)
    for journey_id, journey in journeys.items():
        if journey_id in seen: continue
        start, end = driving_activity_times(journey, info)
        direction = '去程' if journey.direction == 'outbound' else '返程'
        activities.append(Activity(id='drive_' + journey_id, driving_journey_id=journey_id,
            start=start, end=end, title=f'{direction}自驾 · {journey.origin} → {journey.destination}',
            reason='依据本次真实地图驾驶路线安排，普通游览围绕往返驾驶窗口调整。', location=journey.origin,
            origin_location=journey.origin, destination_location=journey.destination, optional=False,
            travel_mode='driving', weather_exposure='transit', evidence_ids=[journey.evidence_id],
            transportation=f'{journey.origin} → {journey.destination} 自驾，约 {journey.duration_seconds / 3600:.1f} 小时；地图路线估计，不含休息与临时停留。',
            practical_tips=['出发前检查轮胎、油量、导航和证件；每连续驾驶约2小时安排休息。',
                            '核对实际起终点、限行、停车与最新路况，不按城市中心点直接出门。']))
        changes.append({'id': 'drive_' + journey_id, 'action': 'add_missing_driving_route'})
    arrival, leaving = datetime.fromisoformat(info['arrival']), datetime.fromisoformat(info['leaving'])
    windows, largest = info['windows'], max(info['windows'], key=lambda row: row['minutes'], default=None)
    for activity in activities:
        if activity.driving_journey_id or protected(activity, req): continue
        old_start, old_end = activity.start, activity.end
        if largest and (activity.start < arrival or activity.end > leaving or
                        (activity.optional and not any(row['date'] == str(activity.start.date()) and row['minutes'] >= 180 for row in windows))):
            start = datetime.fromisoformat(largest['start']); end = datetime.fromisoformat(largest['end'])
            duration = min(max(30, int((activity.end - activity.start).total_seconds() / 60)), int((end - start).total_seconds() / 60))
            activity.start, activity.end = start, start + timedelta(minutes=max(1, duration))
        if (old_start, old_end) != (activity.start, activity.end):
            activity.transfer_minutes = None; activity.transfer_reliability = 'unknown'; activity.transfer_predecessor_id = None
            changes.append({'id': activity.id, 'action': 'rebase_to_driving_window',
                            'before': [old_start.isoformat(), old_end.isoformat()], 'after': [activity.start.isoformat(), activity.end.isoformat()]})
    result.activities = sorted(activities, key=lambda activity: activity.start)
    result.time_skeleton['changes'] = old_info.get('changes', []) + changes
    return result


def mainline_activities(plan, req):
    """Remove administrative time blocks before route queries and scheduling."""
    from .timing import routine_operation,pure_transfer
    removed = {a.id for a in [*plan.activities,*plan.deferred_activities] if routine_operation(a)}
    activities = []
    for activity in plan.activities:
        if activity.id in removed:
            continue
        if not activity.rail_segment_id and not activity.driving_journey_id:
            if pure_transfer(activity) and activity.constraint_source=='model' and not user_booking(activity,req):
                activity.includes_transfer=True
                activity.min_duration_minutes=1
            if re.search(r'入住|寄存|取行李|退房', activity.title) and re.search(r'休息|休整|午休|睡觉|过夜', activity.title):
                activity.title = '回酒店休息'
                if not user_booking(activity, req):
                    activity.fixed_time = False
                    activity.reservation = ''
                    activity.optional = True
            if activity.transfer_predecessor_id in removed:
                activity.transfer_predecessor_id = None
                activity.transfer_minutes = None
                activity.transfer_reliability = 'unknown'
                activity.origin_location = ''
                activity.transportation = ''
        activities.append(activity)
    plan.activities = activities
    plan.deferred_activities = [a for a in plan.deferred_activities if not routine_operation(a)]
    if plan.time_skeleton:
        plan.time_skeleton['changes'] = [row for row in plan.time_skeleton.get('changes', [])
                                         if row.get('id') not in removed]
        pending = [row for row in plan.time_skeleton.get('pending_actions', [])
                   if row['id'] not in removed]
        plan.time_skeleton['pending_actions'] = pending
        if not pending:
            plan.time_skeleton.pop('partial', None)
    return plan


def driving_activity_times(journey, info=None):
    if journey.direction == 'outbound':
        start = datetime.fromisoformat(info['outbound_departure']) if info else None
    else:
        start = datetime.fromisoformat(info['leaving']) if info else None
    if start is None: raise ValueError('DRIVING_TIME_SKELETON_MISSING')
    return start, start + timedelta(minutes=driving_total_minutes(journey))


def protected(activity,req):
    from .quality import must_visit,destination_visit
    from .timing import confirmed_appointment
    return bool(activity.rail_segment_id or activity.driving_journey_id or destination_visit(activity,req) or
                any(name in activity.title or name in activity.location for name in must_visit(req)) or
                user_booking(activity,req) or
                any(activity.location and len(activity.location)>2 and activity.location in text
                    for text in req.hard_constraints))


def user_booking(activity,req):
    names=[activity.location,re.sub(r'博物院|博物馆|风景区|景区|公园','',activity.location)]
    return any(re.search('已预约|已预订|已订|已付款|预约时间|固定时段',text) and
               any(len(name)>=2 and name in text for name in names)
               for text in [*req.hard_constraints,*req.preferences])


def normalize(plan,req):
    """Model times/mandatory labels are suggestions; verified rail is immutable."""
    from .timing import movable_logistics,STATION_ENTRY
    result=mainline_activities(plan.model_copy(deep=True),req)
    if req.transport_mode=='driving': return normalize_driving(result,req)
    info=skeleton(req,result.rail_journeys)
    if not info:
        result.time_skeleton={}
        return result
    old_info=result.time_skeleton
    old_changes=old_info.get('changes',[])
    result.time_skeleton=info
    if old_info.get('partial'):
        result.time_skeleton.update(partial=True,pending_actions=old_info.get('pending_actions',[]))
    changes=[];rail={s.id:(j,s) for j in round_trip(result.rail_journeys) for s in j.segments}
    seen=set();activities=[]
    for a in result.activities:
        if not a.rail_segment_id and not user_booking(a,req):
            from .timing import confirmed_appointment
            a.fixed_time=False
            if confirmed_appointment(a):a.reservation='尚未取得用户确认的预约，开放及可订时段需核实。'
        if a.rail_segment_id in rail:
            if a.rail_segment_id in seen:
                changes.append({'id':a.id,'action':'remove_duplicate_train'});continue
            seen.add(a.rail_segment_id);journey,leg=rail[a.rail_segment_id]
            a.start,a.end=leg.departure,leg.arrival
            a.title=f'{leg.train_code} {leg.from_station}→{leg.to_station}'
            a.reason='依据本次核实的铁路车段安排乘车，其他活动围绕列车实际出发与到达时刻编排；查询快照不代表已经购票。'
            a.location=leg.from_station.removesuffix('站')+'站'
            a.optional=False;a.fixed_time=True;a.includes_transfer=False
            a.constraint_source='tool'
            a.min_duration_minutes=None;a.transfer_minutes=None
            a.buffer_minutes=20 if leg.id==journey.segments[0].id else 0
            a.evidence_ids=list(dict.fromkeys([*a.evidence_ids,journey.evidence_id]))
        elif not protected(a,req):
            if not a.optional or a.fixed_time:changes.append({'id':a.id,'action':'make_suggestion_flexible'})
            a.fixed_time=False
            # Luggage/entry are necessary; a particular restaurant/rest is not.
            a.optional=not movable_logistics(a) and not bool(re.search(r'办理入住|酒店入住|入住酒店',a.title))
        activities.append(a)
    for id,(journey,leg) in rail.items():
        if id in seen:continue
        activities.append(Activity(id='rail_'+id,start=leg.departure,end=leg.arrival,
            title=f'{leg.train_code} {leg.from_station}→{leg.to_station}',reason='依据本次真实查询的车次安排，普通活动围绕此时刻调整。',
            location=leg.from_station.removesuffix('站')+'站',rail_segment_id=id,fixed_time=True,optional=False,
            evidence_ids=[journey.evidence_id],weather_exposure='transit',transportation='铁路时刻来自查询快照。'))
        changes.append({'id':'rail_'+id,'action':'add_missing_verified_train'})
    arrival=datetime.fromisoformat(info['arrival']);leaving=datetime.fromisoformat(info['leaving'])
    windows=info['windows'];largest=max(windows,key=lambda w:w['minutes'],default=None)
    for a in activities:
        if a.rail_segment_id or protected(a,req):continue
        old_start,old_end=a.start,a.end
        if movable_logistics(a) and STATION_ENTRY.search(a.title):
            # Identify entry by station, never by the model's erroneous old time.
            candidates=[s for j in round_trip(result.rail_journeys) for s in j.segments
                        if a.location.removesuffix('站')==s.from_station.removesuffix('站')]
            if candidates:
                leg=min(candidates,key=lambda s:abs((s.departure-a.start).total_seconds()))
                duration=min(40,max(20,a.min_duration_minutes or 20))
                a.start=leg.departure-timedelta(minutes=duration);a.end=leg.departure
                a.min_duration_minutes=duration;a.buffer_minutes=0
                if re.search('早餐|午餐|晚餐|用餐',a.title):
                    a.title=leg.from_station.removesuffix('站')+'站进站安检候车'
                    a.practical_tips=['提前准备餐食；列车跨用餐时段时在车上用餐，不再安排发车后的目的地餐馆。']
        elif movable_logistics(a) and re.search(r'退房|取行李|前往.*站|去往.*站|酒店.*站',a.title):
            a.start=leaving-timedelta(minutes=100 if re.search('退房|取行李',a.title) else 80)
            a.end=a.start+timedelta(minutes=15 if re.search('退房|取行李',a.title) else 45)
            a.min_duration_minutes=15 if re.search('退房|取行李',a.title) else 1
        elif largest and (a.start<arrival or a.end>leaving or
                         (a.optional and not any(w['date']==str(a.start.date()) and w['minutes']>=180 for w in windows))):
            start=datetime.fromisoformat(largest['start']);end=datetime.fromisoformat(largest['end'])
            duration=min(max(30,int((a.end-a.start).total_seconds()/60)),int((end-start).total_seconds()/60))
            a.start=start;a.end=start+timedelta(minutes=max(1,duration))
        if (old_start,old_end)!=(a.start,a.end):
            a.transfer_minutes=None;a.transfer_reliability='unknown';a.transfer_predecessor_id=None
            changes.append({'id':a.id,'action':'rebase_to_verified_window',
                            'before':[old_start.isoformat(),old_end.isoformat()],
                            'after':[a.start.isoformat(),a.end.isoformat()]})
    result.activities=sorted(activities,key=lambda a:a.start)
    result.time_skeleton['changes']=old_changes+changes
    if not info['lodging_nights']:
        for cost in result.costs:
            if cost.category=='lodging' or cost.basis=='room_night':
                cost.basis='total';cost.quantity=1;cost.unit_cents=0;cost.reliability='estimate'
                cost.label='本轮未安排过夜住宿';cost.evidence_ids=list(dict.fromkeys(j.evidence_id for j in result.rail_journeys if j.recommended))
    return result


def solve_with_fallback(plan,req,routes=(),**kwargs):
    """Keep the verified backbone when optional resource logistics block a plan."""
    from .planning_solver import solve_itinerary,schedule_digest
    from .timing import movable_logistics
    full=solve_itinerary(plan,req,routes,**kwargs)
    if not full.time_skeleton or full.computation.get('status') in ('FEASIBLE','OPTIMAL'):return full
    base=normalize(plan,req)
    removed=[a for a in base.activities if not protected(a,req) and
             (movable_logistics(a) or not a.optional)]
    if not removed:return full
    excluded={a.id for a in removed}
    from .planning_candidates import remove_candidates
    remove_candidates(base,excluded)
    chosen=solve_itinerary(base,req,routes,**kwargs)
    if chosen.computation.get('status') not in ('FEASIBLE','OPTIMAL'):return full
    chosen.deferred_activities=list({a.id:a for a in [*chosen.deferred_activities,*removed]}.values())
    chosen.time_skeleton['partial']=True
    chosen.time_skeleton['pending_actions']=[{'id':a.id,'title':a.title,'location':a.location,
        'reason':'接驳或资源条件未核实，未发布具体执行时间'} for a in removed]
    chosen.computation['fallback_from']={'status':full.computation['status'],'issues':full.computation.get('issues',[])}
    chosen.computation['digest']=schedule_digest(chosen)
    return chosen


def bounds(activity,req,journeys,driving_journeys=()):
    if activity.driving_journey_id:
        pair=driving_round_trip(driving_journeys)
        journey=next((item for item in (pair or ()) if item.id==activity.driving_journey_id),None)
        if journey:
            info=driving_skeleton(req,driving_journeys)
            start,end=driving_activity_times(journey,info)
            return [(start,end)]
    from .timing import movable_logistics,temporal_anchor,STATION_ENTRY,STATION_TRANSFER,arrival_transfer
    rail_pair=round_trip(journeys)
    if rail_pair:
        arrival,leaving=rail_pair[0].segments[-1].arrival,rail_pair[1].segments[0].departure
        first_departure,last_arrival=rail_pair[0].segments[0].departure,rail_pair[1].segments[-1].arrival
    else:
        if req.transport_mode!='driving':return []
        pair=driving_round_trip(driving_journeys)
        if not pair:return []
        info=driving_skeleton(req,driving_journeys)
        arrival,leaving=datetime.fromisoformat(info['arrival']),datetime.fromisoformat(info['leaving'])
        first_departure=datetime.fromisoformat(info['outbound_departure'])
        last_arrival=datetime.fromisoformat(info['return_arrival'])
    origin_side=req.origin!=req.destination and bool(activity.city and activity.city.removesuffix('市')==req.origin.removesuffix('市')
        or activity.location.startswith(req.origin))
    checkin=bool(re.search('办理入住|酒店入住|入住酒店',activity.title))
    left,right=(0,24) if movable_logistics(activity) or temporal_anchor(activity) or checkin else (7,22)
    meal=meal_kind(activity)
    if meal and not temporal_anchor(activity):left,right={'breakfast':(6,10),'lunch':(11,14),'dinner':(17,21)}[meal]
    if not temporal_anchor(activity) and re.search('夜游|夜景|夜间游览',activity.title):
        left,right=max(left,18),min(right,23)
    if not temporal_anchor(activity) and re.search('登山|登顶|徒步山路',activity.title) and not re.search('夜游|夜景',activity.title):left,right=max(left,8),min(right,18)
    logistic_day=None
    if not temporal_anchor(activity):
        arriving=arrival_transfer(activity,journeys)
        if re.search('退房|取行李',activity.title) or STATION_TRANSFER.search(activity.title):
            matching_arrivals=[leg.arrival for journey in journeys if journey.recommended for leg in journey.segments
                               if leg.to_station.removesuffix('站') in activity.title]
            logistic_day=min(matching_arrivals,key=lambda dt:abs(dt-activity.start)).date() if arriving else leaving.date()
        if re.search('寄存行李|办理入住|酒店入住|入住酒店',activity.title):logistic_day=arrival.date()
        if not arriving and (STATION_ENTRY.search(activity.title) or STATION_TRANSFER.search(activity.title)):
            if rail_pair:
                departures=[s.departure for j in rail_pair for s in j.segments
                            if activity.location.removesuffix('站')==s.from_station.removesuffix('站')]
                if departures:logistic_day=min(departures,key=lambda d:abs((d-activity.start).total_seconds())).date()
    result=[]
    for i in range((req.returning-req.departure).days+1):
        day=req.departure+timedelta(days=i)
        if logistic_day and day!=logistic_day:continue
        start=datetime.combine(day,time(left),TZ)
        end=datetime.combine(day+timedelta(days=1),time.min,TZ) if right==24 else datetime.combine(day,time(right),TZ)
        if origin_side:
            for a,b in [(start,min(end,first_departure)),(max(start,last_arrival),end)]:
                if b>a:result.append((a,b))
        else:
            start=max(start,arrival);end=min(end,leaving)
            if end>start:result.append((start,end))
    return result


def meal_kind(activity):
    if activity.rail_segment_id:return None
    return next((key for key,text in [('breakfast','早餐'),('lunch','午餐'),('dinner','晚餐')]
                 if text in activity.title),None)


def nearby_arcs(plan,routes):
    """Only ordinary nearby visits may use geometry-based planning estimates."""
    from .planning_solver import TravelArc
    from .timing import movable_logistics,temporal_anchor
    result=list(routes);known={(r.from_id,r.to_id) for r in routes}
    for a in plan.activities:
        for b in plan.activities:
            if a is b or (a.id,b.id) in known or any(temporal_anchor(x) or movable_logistics(x) for x in (a,b)):continue
            if not a.place_reference or not b.place_reference or a.city.removesuffix('市')!=b.city.removesuffix('市'):continue
            lon1,lat1=map(float,a.place_reference.point.split(','));lon2,lat2=map(float,b.place_reference.point.split(','))
            km=math.hypot((lon2-lon1)*math.cos(math.radians((lat1+lat2)/2)),lat2-lat1)*111.2
            if km>3:continue
            minutes=max(10,math.ceil(km/3*60*1.7+10))
            result.append(TravelArc(a.id,b.id,minutes,'estimate',(),'walking',a.location,b.location))
    return result
