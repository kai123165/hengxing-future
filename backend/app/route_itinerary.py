"""Project the saved roadbook into a complete local journey, without replanning."""
from copy import deepcopy
from datetime import timedelta
import re

from .roadbook_timeline import build_timeline,local_time,_kind,Entry

MEALS={'breakfast':'早餐','lunch':'午餐','dinner':'晚餐'}


def place_kind(stop):
    if stop.get('boundary_mode')=='driving':return 'driving'
    if stop.get('event_kind') in ('arrival','departure') or re.search(r'(?:火车|高铁|地铁|汽车)?站$',stop.get('name','')):return 'station'
    if stop.get('kind')=='lodging' or re.search('酒店|宾馆|客栈|民宿|旅馆',stop.get('name','')):return 'hotel'
    if stop.get('kind') in MEALS:return 'meal'
    return 'sight' if stop.get('kind') in ('outdoor','indoor','activity') else 'stop'


def prepare_stop(stop,event_kind=None):
    stop=deepcopy(stop)
    stop['event_kind']=event_kind or stop.get('kind','activity')
    stop['place_kind']=place_kind(stop)
    stop['display_title']=stop.get('title') or stop['name']
    if stop.get('kind') in MEALS:
        stop['location_scope']='area'
        stop['location_note']='就近用餐 · 餐馆未指定'
        stop['name']=re.sub(r'(?:附近|周边|就近)(?:餐馆|用餐|早餐|午餐|晚餐)?$','',stop['name']).strip()
        if not stop['name'] or stop['name'] in ('酒店','景区','餐馆','餐厅','待定'):
            stop['locatable']=False;stop['point']=None
    return stop


def build_route_itinerary(plan,report,evidence):
    from .report import build_map_data,_map_activity,route_map_snapshot
    from .places import candidates,_food,canonical
    data=build_map_data(plan,report,evidence)
    data['view_kind']='full_itinerary';data['route_itinerary_version']=1
    req=plan.requirements
    city=req.destination_location.city if req.destination_location else req.destination
    timeline=build_timeline(plan)
    rail={s.id:(j,s) for j in plan.rail_journeys for s in j.segments}
    driving={j.id:j for j in plan.driving_journeys}
    catalog=candidates(evidence)
    previous_day=None
    known_ids={entry.activity.id for entries in timeline.values() for entry in entries}
    logistics=[]
    ordered=sorted(plan.activities,key=lambda a:local_time(a.start))
    for index,activity in enumerate(ordered):
        if activity.id not in known_ids and _kind(activity,ordered[index-1] if index else None)=='logistics' and re.search('酒店|入住|退房|寄存|行李',activity.title):
            logistics.append(activity)
    for day in data['days']:
        date=day['date'];stops=[];contexts=[]
        entries=timeline.get(req.departure+timedelta(days=day['index']-1),[])
        for entry in entries:
            activity=entry.activity
            pair=rail.get(activity.rail_segment_id)
            journey=driving.get(activity.driving_journey_id)
            if pair:
                trip,leg=pair
                contexts.append({'id':activity.id,'title':f'{leg.train_code} · {leg.from_station} → {leg.to_station}','time':entry.time,'kind':'rail'})
                inbound=trip.direction=='outbound' and leg.id==trip.segments[-1].id and str(local_time(leg.arrival).date())==date
                leaving=trip.direction=='return' and leg.id==trip.segments[0].id and str(local_time(leg.departure).date())==date
                if not inbound and not leaving:continue
                moment=local_time(leg.arrival if inbound else leg.departure)
                name=(leg.to_station if inbound else leg.from_station).removesuffix('站')+'站'
                stop=_map_activity(entry,rail=leg)
                stop.update(id=activity.id+(':arrival' if inbound else ':departure'),name=name,point=None,city=city,
                    start=moment.isoformat(),end=moment.isoformat(),time=moment.strftime('%H:%M')+(' 到达' if inbound else ' 发车'),
                    title=(name+'出站' if inbound else name+'候车返程'),transfer_minutes=None,boundary_mode='rail')
                stops.append(prepare_stop(stop,'arrival' if inbound else 'departure'))
                continue
            if journey:
                contexts.append({'id':activity.id,'title':entry.title,'time':entry.time,'kind':'driving'})
                inbound=journey.direction=='outbound' and str(local_time(activity.end).date())==date
                leaving=journey.direction=='return' and str(local_time(activity.start).date())==date
                if not inbound and not leaving:continue
                moment=local_time(activity.end if inbound else activity.start)
                name=journey.destination if inbound else journey.origin
                point=journey.destination_point if inbound else journey.origin_point
                stop=_map_activity(entry,driving=journey)
                from .roadbook_routes import read_points
                parsed=read_points(point)
                stop.update(id=activity.id+':boundary',name=name,city=city,point=parsed[0] if parsed else None,
                    start=moment.isoformat(),end=moment.isoformat(),time=moment.strftime('%H:%M'),
                    title=('抵达'+name if inbound else '从'+name+'出发返程'),transfer_minutes=None,boundary_mode='driving')
                stops.append(prepare_stop(stop,'arrival' if inbound else 'departure'))
                continue
            if entry.kind=='unverified_transport':
                contexts.append({'id':activity.id,'title':entry.title,'time':entry.time,'kind':'unverified'})
                continue
            stop=prepare_stop(_map_activity(entry),entry.kind)
            if stop.get('kind') in MEALS and any(_food(row) and canonical(row['name'])==canonical(stop['name']) for row in catalog):
                stop['location_scope']='venue';stop['location_note']='';stop['place_kind']='meal'
            stops.append(stop)
        for activity in logistics:
            if str(local_time(activity.start).date())==date:
                entry=Entry(activity,'logistics',activity.title,f'{local_time(activity.start):%H:%M}—{local_time(activity.end):%H:%M}', '', ())
                stop=prepare_stop(_map_activity(entry),'logistics')
                prior=[s for s in stops if s['end']<=stop['start']]
                previous=max(prior,key=lambda s:s['end']) if prior else None
                if previous and canonical(previous['name'])==canonical(stop['name']) and previous['city']==stop['city']:
                    previous.setdefault('related_actions',[]).append({'id':activity.id,'title':activity.title,'time':entry.time})
                else:stops.append(stop)
        stops.sort(key=lambda stop:stop['start'])
        # A known hotel from the preceding evening remains the next day's origin.
        # It is a departure context, not a newly scheduled hotel activity.
        if stops and previous_day and previous_day.get('kind')=='lodging' and previous_day.get('place_kind')=='hotel' and stops[0].get('event_kind')!='arrival':
            first=next((a for a in ordered if a.id==stops[0]['id']),None)
            origin=first.origin_location if first else ''
            if (not origin or origin==previous_day['name']) and stops[0]['name']!=previous_day['name']:
                begin=deepcopy(previous_day)
                begin.pop('route_from_previous',None)
                begin.update(id='day-start-'+date,name=previous_day['name'],title='从酒店出发',display_title='从酒店出发',
                    event_kind='day_start',kind='lodging',kind_label='出发',note='接续前一天的住宿地点',transfer_minutes=None)
                if first and first.transfer_before_start and first.transfer_minutes is not None:
                    departure=local_time(first.start)-timedelta(minutes=first.transfer_minutes+first.buffer_minutes)
                    begin.update(start=departure.isoformat(),end=departure.isoformat(),time=f'{departure:%H:%M} 出发')
                else:begin.update(start=stops[0]['start'],end=stops[0]['start'],time='出发时间见行程')
                stops.insert(0,begin)
        day['stops']=stops;day['travel_context']=contexts
        previous_day=stops[-1] if stops else None
    return route_map_snapshot(data,evidence)
