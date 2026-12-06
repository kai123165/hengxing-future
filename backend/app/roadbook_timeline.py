"""Project validated itinerary activities into one reader-facing daily timeline."""

from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
import re

from .contracts import Activity,DayGuide
from .journey_time import TZ, meal_kind
from .timing import PLANNED_LOGISTICS, STATION_ENTRY, STATION_TRANSFER, boarding_links, station_key, temporal_anchor


CLOCK = re.compile(
    r'(?<!\d)(?:(?:[01]?\d|2[0-3])[:：][0-5]\d(?:[:：][0-5]\d)?|24[:：]00)(?!\d)'
    r'|(?<![\d一二三四五六七八九十])(?:\d{1,2}|[零一二三四五六七八九十两]{1,3})[点时](?:钟|半|[零一二三四五六七八九十两\d]{1,3}分)?(?![位览])'
)
MEALS = {'breakfast': '早餐', 'lunch': '午餐', 'dinner': '晚餐'}
MODES = {'walking': '步行', 'transit': '公共交通', 'driving': '驾车'}
OTHER_LOGISTICS = re.compile(r'^(?:办理)?(?:入住|退房|寄存|取行李|领取行李|出站|下车|下站|停车|加油|取车|还车)')
LEGACY_TRANSPORT = re.compile(r'^[GDCZTK]\d{2,}\b|^(?:去程|返程)(?:铁路|高铁|列车|自驾|驾驶|驾车)')


def synchronize_daily_guides(plan,req):
    """Calendar labels and day count come from confirmed dates and calculated activities."""
    by_date=defaultdict(list)
    for guide in plan.daily_guides:
        by_date[guide.date].append(guide)
    guides=[]
    for offset in range((req.returning-req.departure).days+1):
        day=req.departure+timedelta(days=offset)
        entries=by_date[day]
        activities=[a for a in plan.activities if a.start.date()<=day<=a.end.date()]
        def relabel(text):
            return re.sub(r'^第[一二三四五六七八九十\d]+天',f'第{offset+1}天',text)
        for activity in activities:
            if activity.start.date()==day:
                activity.title=relabel(activity.title)
        theme=relabel(entries[0].theme) if entries else '、'.join(a.location for a in activities if a.location)
        fields={field:list(dict.fromkeys(text for guide in entries for text in getattr(guide,field)))
                for field in ('cutbacks','rain_plan','practical_tips')}
        guides.append(DayGuide(date=day,theme=theme,overview=' → '.join(a.title for a in activities),**fields))
    plan.daily_guides=guides


def local_time(value):
    return value.astimezone(TZ) if value.utcoffset() is not None else value.replace(tzinfo=TZ)


def without_clock(value):
    text = CLOCK.sub('', str(value or ''))
    return text.strip(' —–~～，。；;：:')


def advice(value):
    """Keep travel tips whose meaning does not depend on a model-written clock."""
    return '。'.join(part.strip() for part in re.split(r'[。；;\n]+', str(value or ''))
                    if part.strip() and not CLOCK.search(part))


def has_schedule(plan):
    return not plan.computation.get('engine') or plan.computation.get('status') in ('FEASIBLE', 'OPTIMAL')


@dataclass(frozen=True)
class Entry:
    activity: Activity
    kind: str
    title: str
    time: str
    route: str
    notes: tuple[str, ...]
    continuing: bool = False


def _kind(activity, previous):
    if activity.rail_segment_id:
        return 'rail'
    if activity.driving_journey_id:
        return 'driving'
    if temporal_anchor(activity):
        return 'appointment'
    title = without_clock(activity.title)
    if STATION_ENTRY.search(title) and not meal_kind(activity):
        return 'logistics'
    if meal := meal_kind(activity):
        return meal
    if re.search(r'用餐|吃饭|就餐|餐饮', title):
        hour = local_time(activity.start).hour
        return 'breakfast' if hour < 11 else 'lunch' if hour < 16 else 'dinner'
    if re.search(r'酒店|住宿|旅馆|民宿', activity.location + title) and re.search(r'休息|午休|住宿|过夜|睡觉', title):
        return 'lodging'
    if LEGACY_TRANSPORT.search(title):
        return 'unverified_transport'
    if PLANNED_LOGISTICS.search(title) or OTHER_LOGISTICS.search(title):
        return 'logistics'
    if STATION_TRANSFER.search(title) or activity.includes_transfer and re.match(r'^(?:前往|去往|离开|从.+前往|返回|抵达)', title):
        origin = activity.origin_location or (previous.location if previous and not previous.rail_segment_id else '')
        destination = activity.destination_location or activity.location
        if origin and destination and station_key(origin) == station_key(destination) and activity.transfer_minutes == 0:
            return 'logistics'
        return 'transfer'
    return 'activity'


def _time_label(activity, day, kind, timed):
    if not timed or kind == 'unverified_transport':
        return '时间待核实'
    start, end = local_time(activity.start), local_time(activity.end)
    left = datetime.combine(day, datetime.min.time(), TZ)
    right = left + timedelta(days=1)
    label = f'{max(left, start):%H:%M}—' + ('24:00' if end >= right else f'{end:%H:%M}')
    if start.date() < day:
        return label + '（接续前一晚）'
    if kind == 'rail':
        return label
    if kind == 'appointment':
        return label + '（固定）'
    if kind == 'driving':
        return label + '（驾驶与途中休息参考）'
    if kind == 'transfer':
        return label + '（接驳参考）'
    if activity.transfer_minutes and (activity.includes_transfer or not activity.transfer_before_start):
        return label + '（参考，含短途接驳）'
    return label + '（参考）'


def _route(activity, previous, rail, driving, kind):
    if kind == 'rail' and (leg := rail.get(activity.rail_segment_id)):
        return f'{leg.from_station} → {leg.to_station} · {leg.train_code}'
    if kind == 'driving' and (journey := driving.get(activity.driving_journey_id)):
        minutes = (journey.duration_seconds + 59) // 60
        return f'{journey.origin} → {journey.destination} · 预计驾驶 {minutes} 分钟'
    if kind == 'unverified_transport':
        return '班次或路线待核实'
    destination = without_clock(activity.destination_location or activity.location)
    origin = without_clock(activity.origin_location)
    if not origin and previous:
        leg = rail.get(previous.rail_segment_id)
        journey = driving.get(previous.driving_journey_id)
        origin = without_clock(leg.to_station if leg else journey.destination if journey else previous.location)
    if not origin or not destination:
        return '接驳待核实' if kind == 'transfer' else ''
    if station_key(origin) == station_key(destination):
        return ''
    duration = activity.transfer_minutes
    timing = f'预计 {duration} 分钟' if duration else '耗时待核实'
    if duration and kind != 'logistics':
        start = local_time(activity.start)
        leave = start - timedelta(minutes=duration+activity.buffer_minutes) if activity.transfer_before_start else start
        departure = leave.strftime('%H:%M' if leave.date() == start.date() else '%m-%d %H:%M')
        timing += f'，计划 {departure} 出发'
    return f'{origin} → {destination} · {MODES[activity.travel_mode]}，{timing}'


def build_timeline(plan):
    """Include actual activities only. Group the logistics around the next meaningful stop."""
    by_day = defaultdict(list)
    timed = has_schedule(plan)
    rail = {s.id: s for j in plan.rail_journeys for s in j.segments}
    driving = {j.id: j for j in plan.driving_journeys}
    activities = sorted(plan.activities, key=lambda a: (local_time(a.start), a.id))
    by_id = {a.id: a for a in activities}
    boarding = boarding_links(plan) if timed else {}
    notes = []
    for index, activity in enumerate(activities):
        previous = activities[index - 1] if index else None
        kind = _kind(activity, previous)
        if not timed and (kind != 'rail' or activity.rail_segment_id not in rail):
            continue
        title = without_clock(activity.title) or activity.location
        route_previous = by_id.get(activity.transfer_predecessor_id) if activity.transfer_predecessor_id else previous
        if kind == 'logistics':
            if activity.id not in boarding:
                note = '留出车站衔接时间' if STATION_TRANSFER.search(title) and activity.transfer_minutes == 0 else title
                detour = _route(activity, route_previous, rail, driving, kind)
                if detour:
                    note += f'（{detour}）'
                windows = [w.closes for w in activity.visit_windows
                           if w.evidence_ids and w.opens <= activity.start <= activity.end <= w.closes]
                if windows:
                    note += f'，最晚 {local_time(min(windows)):%m-%d %H:%M} 完成'
                notes.append((local_time(activity.start).date(), note))
            continue
        if kind == 'lodging' and re.search(r'办理入住|入住.*休', title):
            title = '到酒店休息'
        if kind == 'rail' and (leg := rail.get(activity.rail_segment_id)):
            activity = activity.model_copy(update={'start': leg.departure, 'end': leg.arrival})
        route = _route(activity, route_previous, rail, driving, kind)
        start, end = local_time(activity.start), local_time(activity.end)
        hints = [note for day, note in notes if day == start.date()]
        for day, note in notes:
            if day != start.date() and by_day[day]:
                last = by_day[day][-1]
                by_day[day][-1] = replace(last, notes=tuple(dict.fromkeys([*last.notes, note])))
        notes.clear()
        if timed and kind == 'rail':
            entries = []
            for item in reversed(activities[:index]):
                if boarding.get(item.id) != activity.id:
                    break
                entries.append(item)
            if entries:
                first = entries[-1]
                arrival = local_time(first.start)
                if first.includes_transfer and not first.transfer_before_start and first.transfer_minutes is not None:
                    arrival += timedelta(minutes=first.transfer_minutes)
                if first.origin_location and first.location and station_key(first.origin_location) != station_key(first.location) and first.transfer_minutes:
                    leave = local_time(first.start)
                    if first.transfer_before_start or not first.includes_transfer:
                        leave -= timedelta(minutes=first.transfer_minutes+first.buffer_minutes)
                    hints.append(f'计划 {leave:%m-%d %H:%M} 从{without_clock(first.origin_location)}出发')
                if not first.includes_transfer or first.transfer_before_start or first.transfer_minutes is not None:
                    hints.append(f'计划于 {arrival:%m-%d %H:%M} 前到站，预留安检与候车时间')
                else:
                    hints.append('确认到站接驳耗时，并预留安检与候车时间')
            elif activity.buffer_minutes:
                latest = start - timedelta(minutes=activity.buffer_minutes)
                if activity.origin_location and activity.location and station_key(activity.origin_location) != station_key(activity.location) and activity.transfer_minutes:
                    leave = latest - timedelta(minutes=activity.transfer_minutes)
                    hints.append(f'计划 {leave:%m-%d %H:%M} 从{without_clock(activity.origin_location)}出发')
                hints.append(f'按当前排程预留 {activity.buffer_minutes} 分钟，计划于 {latest:%m-%d %H:%M} 前到站')
        for offset in range((end.date() - start.date()).days + 1):
            day = start.date() + timedelta(days=offset)
            if offset and end == datetime.combine(day, datetime.min.time(), TZ):
                break
            time = _time_label(activity, day, kind, timed or kind == 'rail' and activity.rail_segment_id in rail)
            by_day[day].append(Entry(activity, kind, title, time, route if timed or kind == 'rail' else '',
                                     tuple(dict.fromkeys(hints)) if not offset else (), bool(offset)))
    for day, note in notes:
        if by_day[day]:
            last = by_day[day][-1]
            by_day[day][-1] = replace(last, notes=tuple(dict.fromkeys([*last.notes, note])))
    return by_day
