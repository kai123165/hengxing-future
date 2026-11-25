"""Flexible sightseeing windows include local travel; fixed departures stay strict."""
import re

STATION_ENTRY=re.compile(r'候车|进站|安检|站内换乘|换乘等待|中转等待')
STATION_TRANSFER=re.compile(r'(?:前往|接驳|打车|地铁|公交|乘车|步行|抵达|去往|酒店到).*(?:火车站|高铁站|车站|[东西南北]站|站$)|站.*接驳|出站.*(?:打车|乘车|地铁)')
PLANNED_LOGISTICS=re.compile(r'退房|取行李|寄存行李')


def confirmed_appointment(activity):
    return any(re.search(r'已预约|已预订|预约时间|固定时段|不可迟到',clause)
        and not re.search(r'如已|若已|未预约|未预订|待确认|需确认|需核对|未确认|建议|自行|以.*为准',clause)
        for clause in re.split(r'[，,。；;]',activity.reservation))


def movable_logistics(activity):
    return not activity.rail_segment_id and bool(
        STATION_ENTRY.search(activity.title) or STATION_TRANSFER.search(activity.title) or PLANNED_LOGISTICS.search(activity.title))


def temporal_anchor(activity):
    return bool(activity.rail_segment_id or activity.driving_journey_id or confirmed_appointment(activity) or activity.fixed_time and not movable_logistics(activity))


def station_key(name):
    return re.sub(r'\s+','',name).removesuffix('站')


def rail_waits(plan):
    """Identify interchange blocks by verified segment stations/codes, not old slots."""
    scheduled={a.rail_segment_id:a for a in plan.activities if a.rail_segment_id}
    result={}
    for a in plan.activities:
        if a.rail_segment_id or confirmed_appointment(a) or not re.search('站内换乘|换乘等待|中转等待',a.title):continue
        candidates=[]
        for journey in plan.rail_journeys:
            for before,after in zip(journey.segments,journey.segments[1:]):
                station=station_key(before.to_station)
                if (station!=station_key(after.from_station) or before.id not in scheduled or after.id not in scheduled
                    or after.departure<=before.arrival):continue
                codes=before.train_code in a.title and after.train_code in a.title
                if codes or station in a.title or station==station_key(a.location):
                    candidates.append((abs((a.start-before.arrival).total_seconds()),scheduled[before.id],scheduled[after.id]))
        if candidates:
            _,before,after=min(candidates,key=lambda row:row[0]);result[a.id]=(before,after)
    return result


def align_rail_waits(plan):
    legs={s.id:s for j in plan.rail_journeys for s in j.segments}
    bounds_by_id=rail_waits(plan)
    for a in plan.activities:
        bounds=bounds_by_id.get(a.id)
        if not bounds:continue
        before,after=bounds
        a.start=legs[before.rail_segment_id].arrival;a.end=legs[after.rail_segment_id].departure
        a.location=station_key(legs[before.rail_segment_id].to_station)+'站'
        a.origin_location=a.destination_location=a.location
        a.transfer_predecessor_id=before.id;a.transfer_minutes=0;a.transfer_reliability='real'
        a.includes_transfer=True;a.fixed_time=False
        a.transportation='同站换乘窗口来自前后真实车次，无额外市内接驳。'


def fixed(activity):
    return bool(temporal_anchor(activity) or STATION_ENTRY.search(activity.title) or
        re.search(r'赶车|赶飞机|登机|航班|[GDCZTK]\d{2,}', activity.title, re.I))


def required_before(before,after):
    required=(after.transfer_minutes or 0)+after.buffer_minutes
    if before.includes_transfer and before.location and before.location==after.location:
        required=after.buffer_minutes
    if after.transfer_before_start:return required
    if not fixed(after) or (after.includes_transfer and not temporal_anchor(after)):
        within=(after.end-after.start).total_seconds()/60
        required=max(0,required-max(0,within-(0 if after.includes_transfer else 15)))
    return required


def check(activities, issue):
    for index,(before,after) in enumerate(zip(activities,activities[1:])):
        if before.end.utcoffset() is None or after.start.utcoffset() is None:continue
        gap=(after.start-before.end).total_seconds()/60
        # Flexible blocks include local travel as in a practical travel guide.
        # Fixed departures still need travel BEFORE their start time.
        required=required_before(before,after)
        overlap=max(0,-gap)
        shortfall=max(0,required-gap) if after.transfer_minutes is not None else overlap
        if not shortfall:continue
        # Following fixed appointments also bound accumulated slippage upstream.
        day=after.start.date()
        anchor=next((j for j in range(index+2,len(activities)) if activities[j].start.date()==day and fixed(activities[j])),None)
        slack=float('inf')
        if anchor is not None:
            slack=sum((activities[j].start-activities[j-1].end).total_seconds()/60
                -required_before(activities[j-1],activities[j]) for j in range(index+2,anchor+1))
        soft=not fixed(after) and not (overlap and fixed(before)) and overlap<=30 and shortfall<=30 and shortfall<=slack
        if soft:
            issue('SCHEDULE_FLEX','unknown',f'{after.start:%m-%d}「{after.title}」为参考时段，可稍晚开始或缩短前项游览，固定车次及预约不顺延。')
        elif gap<0:issue('TIME_OVERLAP','fail',after.id)
        elif after.transfer_minutes is not None:
            issue('TRANSFER_BUFFER_SHORT','fail',f'{after.id} 与 {before.id} 间隔 {gap:g} 分钟，至少需要 {required} 分钟；请重排或缩短可选活动，不能影响固定车次或预约')
