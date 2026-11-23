"""Finish ordinary scheduling as a flexible day outline rather than user negotiation."""
from datetime import datetime,time,timedelta,timezone
from .timing import STATION_ENTRY, required_before, station_key, temporal_anchor

TIME_CODES={'TIME_OVERLAP','TRANSFER_BUFFER_SHORT','ACTIVITY_DATE','DAY_MISSING','TIMEZONE_MISSING','ACTIVITIES_MISSING'}

def anchor(a):
    return temporal_anchor(a)


def pack_rail_preparations(plan):
    """Place adjustable station blocks backwards from their actual train."""
    legs={s.id:s for journey in plan.rail_journeys for s in journey.segments}
    ordered=sorted(plan.activities,key=lambda a:a.start)
    packed=set()
    for i,train in enumerate(ordered):
        leg=legs.get(train.rail_segment_id)
        if not leg or train.start!=leg.departure:continue
        station=station_key(leg.from_station)
        preparation=[]
        for item in reversed(ordered[:i]):
            if (anchor(item) or item.id in packed or item.start.date()!=train.start.date()
                or station_key(item.location)!=station or not (item.includes_transfer or STATION_ENTRY.search(item.title))):
                break
            preparation.append(item)
        if not preparation:continue
        # Keep a valid planned chain. Recalculate only when it conflicts or lacks entry time.
        chain=[*reversed(preparation),train]
        if not any(
            (after.start-before.end).total_seconds()<60*required_before(before,after)
            for before,after in zip(chain,chain[1:])
        ):
            first_index=i-len(preparation)
            if not first_index or (chain[0].start-ordered[first_index-1].end).total_seconds()>=60*required_before(ordered[first_index-1],chain[0]):
                continue
        cursor=train.start
        following=train
        changes=[]
        for item in preparation:
            gap=required_before(item,following)
            duration=max(15,int((item.end-item.start).total_seconds()/60))
            if STATION_ENTRY.search(item.title) and (not item.includes_transfer or item.transfer_minutes==0):
                duration=max(20,min(duration,45))
            elif item.transfer_minutes is not None:
                extra=15 if any(word in item.title for word in ('退房','取行李','寄存行李')) else 0
                duration=max(15,item.transfer_minutes+item.buffer_minutes+extra)
            end=cursor-timedelta(minutes=gap)
            start=end-timedelta(minutes=duration)
            changes.append((item,start,end))
            cursor=start
            following=item.model_copy(update={'start':start,'end':end})
        if cursor.date()!=train.start.date():continue
        for item,start,end in changes:
            item.start=start;item.end=end
            item.time_label=''
            packed.add(item.id)
    return packed

def flexible(plan,req):
    plan=plan.model_copy(deep=True)
    plan.schedule_mode='flexible'
    tz=timezone(timedelta(hours=8))
    from .quality import enabled
    if not enabled():
        for a in plan.activities:
            if anchor(a):continue
            d=min(req.returning,max(req.departure,a.start.date()))
            a.start=datetime.combine(d,a.start.time().replace(tzinfo=None),tzinfo=tz)
            a.end=datetime.combine(d,a.end.time().replace(tzinfo=None),tzinfo=tz)
            if a.end<=a.start:a.end=a.start+timedelta(minutes=30)
            if a.end.date()>req.returning:a.end=datetime.combine(d,time(23,59),tzinfo=tz)
            a.time_label='上午弹性安排' if a.start.hour<12 else '下午弹性安排' if a.start.hour<18 else '晚间弹性安排'
        return plan
    from .quality import TRAIN
    # Candidate trains remain conditional, but their observed times cannot move.
    preparations=pack_rail_preparations(plan)
    def pinned(a):
        codes={code.upper() for code in TRAIN.findall(a.title)}
        return a.id in preparations or anchor(a) or any(s.train_code.upper() in codes and a.start==s.departure and a.end==s.arrival
            for j in plan.rail_journeys for s in j.segments)
    anchors=sorted([a for a in plan.activities if pinned(a)],key=lambda a:a.start)
    packed=list(anchors);deferred=list(plan.deferred_activities)
    outbound=[s for j in plan.rail_journeys if j.recommended and j.direction=='outbound' for s in j.segments]
    returning=[s for j in plan.rail_journeys if j.recommended and j.direction=='return' for s in j.segments]
    from .quality import required_activity
    for n in range((req.returning-req.departure).days+1):
        day=req.departure+timedelta(days=n)
        begin=datetime.combine(day,time(7),tzinfo=tz);end=datetime.combine(day,time(22),tzinfo=tz)
        blocks=[];cursor=begin
        for a in anchors:
            before_minutes=(a.transfer_minutes or 0)+a.buffer_minutes
            if a.id in preparations and a.includes_transfer:before_minutes=0
            left=a.start-timedelta(minutes=before_minutes)
            if left>end or a.end<begin:continue
            if cursor<min(left,end):blocks.append([cursor,min(left,end)])
            cursor=max(cursor,a.end)
        if cursor<end:blocks.append([cursor,end])
        candidates=sorted([a for a in plan.activities if not pinned(a) and min(req.returning,max(req.departure,a.start.date()))==day],key=lambda a:a.start)
        previous_candidate=None
        for a in candidates:
            required=required_activity(a,req)
            duration=max(15,int((a.end-a.start).total_seconds()/60))
            transit=(a.transfer_minutes or 0)+a.buffer_minutes
            minimum=transit+(0 if a.includes_transfer else 30)
            desired=max(minimum,min(duration,180))
            earliest=begin;latest=end
            if not a.city or a.city.removesuffix('市')==req.weather_area.removesuffix('市'):
                if outbound:earliest=max(earliest,max(s.arrival for s in outbound))
                if returning:latest=min(latest,min(s.departure for s in returning)-timedelta(minutes=30))
            selected=None
            for window in blocks:
                base=max(window[0],earliest,previous_candidate.end if previous_candidate else begin)
                preferred=max(base,datetime.combine(day,a.start.time().replace(tzinfo=None),tzinfo=tz))
                for start in dict.fromkeys((preferred,base)):
                    before=max((b for b in packed if b.end<=start),key=lambda b:b.end,default=None)
                    if before:
                        preview=a.model_copy(update={'start':start,'end':start+timedelta(minutes=desired)})
                        start=max(start,before.end+timedelta(minutes=required_before(before,preview)))
                    available=(min(window[1],latest)-start).total_seconds()/60
                    # Unbooked required stops may shorten, but cannot disappear.
                    if available>=minimum:
                        selected=(window,start,min(desired,available));break
                if selected:break
            if not selected:
                if required:packed.append(a);previous_candidate=a # Validator retains an unresolved mandatory constraint.
                else:deferred.append(a)
                continue
            window,start,minutes=selected;a.start=start;a.end=start+timedelta(minutes=minutes);window[0]=a.end
            a.time_label='上午弹性安排' if a.start.hour<12 else '下午弹性安排' if a.start.hour<18 else '晚间弹性安排'
            packed.append(a)
            previous_candidate=a
    plan.activities=sorted(packed,key=lambda a:a.start)
    plan.deferred_activities=list({a.id:a for a in deferred}.values())
    for g in plan.daily_guides:
        current=[a for a in plan.activities if a.start.date()==g.date]
        if current:g.overview='按固定交通与预约安排，当天动线为：'+' → '.join(a.title for a in current)+'。普通游览可依体力缩短，不顺延固定事项。'
        removed=[a.title for a in deferred if a.start.date()==g.date]
        if removed:g.cutbacks=list(dict.fromkeys([*g.cutbacks,'未放入本轮日程：'+'、'.join(removed)+'；仅在时间与天气允许时再考虑。']))
    return plan
