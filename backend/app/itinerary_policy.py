"""Travel-day content targets, separate from calendar coverage and route feasibility."""
from datetime import datetime, time, timedelta
import re

from .journey_time import TZ


def early_return_requested(req):
    return any(re.search(r'(?:早上|清晨|上午).{0,8}(?:返程|回去|返回|回家)|(?:返程|回去|返回|回家).{0,8}(?:早上|清晨|上午)', clause)
               and not re.search(r'不要|不能|不想|不接受|避免|不允许',clause)
               for rule in [*req.preferences, *req.hard_constraints] for clause in re.split(r'[，,。；;]',rule))


def rest_trip_requested(req):
    return any(re.search(r'不(?:用|要)?安排景点|只(?:想)?休息|以休息为主|酒店(?:度假|为主)|自由活动为主', rule)
               for rule in [*req.preferences, *req.hard_constraints])


def rail_visit_windows(pair, req):
    """Compare daytime at the destination, leaving an hour for each station leg."""
    start = pair[0].segments[-1].arrival + timedelta(minutes=60)
    end = pair[1].segments[0].departure - timedelta(minutes=60)
    result = []
    for index in range((req.returning - req.departure).days + 1):
        day = req.departure + timedelta(days=index)
        left = max(start, datetime.combine(day, time(9), TZ))
        right = min(end, datetime.combine(day, time(20), TZ))
        result.append(max(0, int((right - left).total_seconds() / 60)))
    return result


def rail_pair_quality(pair, req):
    """Do not trade away the second travel day to save a small fare difference."""
    windows = rail_visit_windows(pair, req)
    multi_day = req.returning > req.departure
    returning = pair[1].segments[0].departure.astimezone(TZ)
    departure = pair[0].segments[0].departure.astimezone(TZ)
    home = pair[1].segments[-1].arrival.astimezone(TZ)
    early_return = int(returning.hour<12) if multi_day and not early_return_requested(req) else 0
    # Comfort is a preference, never a reason to discard the only real route.
    uncomfortable = max(0, 6 * 60 - departure.hour * 60 - departure.minute) + max(0, home.hour * 60 + home.minute - 23 * 60)
    targets = windows[:-1] if early_return_requested(req) and multi_day else windows
    return (early_return, uncomfortable, sum(max(0, 360 - minutes) for minutes in targets))


def trip_pace(req):
    """Relaxed trips should not be judged by the same visit quota as packed trips."""
    from .intake import intent_clauses
    clauses = intent_clauses('，'.join([*req.preferences, *req.hard_constraints]))
    positive = ' '.join(part for part in clauses if not re.search(r'不(?:想|要|喜欢)|无需|避免|拒绝|别', part))
    if re.search(r'轻松|休闲|悠闲|慢游|宽松|佛系', positive) or any(
        re.search(r'不(?:想|要)?(?:太)?赶|少折返|别太赶', part) for part in clauses
    ):
        return 'relaxed'
    if re.search(r'丰富|充实|紧凑|多玩|多逛|尽量多|多安排|多去|多拍|拍够|多留照片', positive):
        return 'rich'
    return 'balanced'


def visit_targets(minutes, pace):
    if pace=='relaxed':
        minimum=2 if minutes>=360 else 1 if minutes>=150 else 0
        suggested=min(2,minimum+1) if minimum else 0
    elif pace=='rich':
        minimum=3 if minutes>=480 else 2 if minutes>=240 else 1 if minutes>=150 else 0
        suggested=min(4,minimum+1) if minimum else 0
    else:
        minimum=2 if minutes>=300 else 1 if minutes>=150 else 0
        suggested=3 if minimum==2 else minimum
    return minimum,suggested


def content_targets(req, skeleton):
    """Conservative targets for actual usable days, not fictitious full days in transit."""
    targets = []
    pace=trip_pace(req)
    for window in skeleton.get('windows', []):
        start, end = datetime.fromisoformat(window['start']), datetime.fromisoformat(window['end'])
        day = start.astimezone(TZ).date()
        left = max(start, datetime.combine(day, time(9), TZ))
        right = min(end, datetime.combine(day, time(20), TZ))
        minutes = max(0, int((right - left).total_seconds() / 60) - 60)
        # Long-haul arrival/departure days can genuinely have no sightseeing time.
        minimum, suggested = visit_targets(minutes, pace)
        if req.destination_location and req.destination_location.kind=='spot': minimum=min(minimum,1)
        if rest_trip_requested(req): minimum = 0; suggested = 0
        meals = []
        if minutes >= 150:
            for kind, first, last in [('lunch', 12, 14), ('dinner', 18, 20)]:
                overlap = min(right, datetime.combine(day, time(last), TZ)) - max(left, datetime.combine(day, time(first), TZ))
                if overlap.total_seconds() >= 3600: meals.append(kind)
        targets.append(dict(date=str(day), usable_minutes=minutes, minimum_visits=minimum,
                            suggested_visits=suggested, minimum_onsite_minutes=45*minimum, meals=meals, pace=pace))
    return targets


def visit_activity(activity):
    from .journey_time import meal_kind
    from .timing import movable_logistics, routine_operation,pure_transfer
    if activity.rail_segment_id or activity.driving_journey_id or meal_kind(activity): return False
    if movable_logistics(activity) or routine_operation(activity) or pure_transfer(activity): return False
    if re.search(r'用餐|吃饭|就餐|餐饮|早餐|午餐|晚餐|休息|休整|午休|睡觉|过夜|自由活动|自由安排', activity.title): return False
    if activity.includes_transfer and (re.match(r'^(?:前往|去往|离开|返回|抵达|从.+前往)', activity.title)
                                       or '接驳' in activity.title): return False
    return True


def content_gaps(report):
    """A feasible sparse schedule still needs the missing candidate connections."""
    codes={'DAY_MISSING','SCHEDULE_CONTENT_SPARSE','SCHEDULE_VISIT_TOO_SHORT','SCHEDULE_MEAL_MISSING'}
    return [issue for issue in report.get('itinerary_quality',{}).get('issues',[]) if issue['code'] in codes]


def meal_required(req,kind):
    label={'lunch':'午餐','dinner':'晚餐','breakfast':'早餐'}[kind]
    return any(label in rule and not re.search('不吃|不安排|跳过|无需|不要',rule) for rule in req.hard_constraints)


def add_meal_candidates(plan,req):
    """Offer a nearby unbooked meal at an existing itinerary location for required meal windows."""
    from .contracts import Activity
    from .journey_time import meal_kind
    for target in content_targets(req,plan.time_skeleton):
        day=datetime.fromisoformat(target['date']).date()
        anchors=[a for a in plan.activities if a.start.date()==day and a.location
                 and not a.rail_segment_id and not a.driving_journey_id and not meal_kind(a)]
        for kind in target['meals']:
            hour,label={'lunch':(12,'午餐'),'dinner':(18,'晚餐')}[kind]
            start=datetime.combine(day,time(hour),TZ)
            if not anchors:continue
            anchor=min(anchors,key=lambda a:abs((a.end-start).total_seconds()))
            if any(meal_kind(a)==kind and a.start.date()==day and a.location==anchor.location for a in plan.activities):
                continue
            identifier=f'meal-{day}-{kind}-{anchor.id}'
            if any(a.id==identifier for a in plan.activities):continue
            plan.activities.append(Activity(id=identifier,title=f'{anchor.location}周边{label}（餐馆待确认）',
                start=start,end=start+timedelta(minutes=30),location=anchor.location,city=anchor.city,
                reason='在已有活动地点周边预留就近用餐时间，具体餐馆与营业情况待确认。',
                min_duration_minutes=30,buffer_minutes=0,transfer_minutes=0,transfer_reliability='estimate',
                travel_mode='walking',place_reference=anchor.place_reference,evidence_ids=anchor.evidence_ids,
                cost_notes='计入原有餐饮费用口径，具体消费待核实。',constraint_source='model',optional=True))
    return plan


def early_return_notice(plan, req):
    from .journey_time import round_trip
    pair=round_trip(plan.rail_journeys) if req.transport_mode=='rail' else None
    if pair and req.returning>req.departure and not early_return_requested(req):
        leaving=pair[1].segments[0].departure.astimezone(TZ)
        if leaving.hour<12:
            days=(req.returning-req.departure).days+1
            day_label='第二天' if days==2 else f'第{days}天'
            duration_label='两个' if days==2 else str(days)+'个'
            return f'当前返程为{leaving:%m-%d %H:%M}，{day_label}主要用于返程，不能按{duration_label}完整游玩日理解；应优先比较下午或晚上返程，受实际班次限制时明确说明。'
    return ''


def content_quality(plan, req):
    from .journey_time import skeleton, driving_skeleton, meal_kind
    info = driving_skeleton(req, plan.driving_journeys) if req.transport_mode == 'driving' else skeleton(req, plan.rail_journeys)
    targets = content_targets(req, info)
    issues, days = [], []
    if notice:=early_return_notice(plan,req):
        issues.append(dict(code='SCHEDULE_EARLY_RETURN',status='unknown',detail=notice))
    walking_requested=any(re.search(r'全程步行|只(?:能|想)?步行|徒步|不坐车|不乘车', rule) for rule in [*req.preferences,*req.hard_constraints])
    if targets and not walking_requested:
        for activity in plan.activities:
            if activity.travel_mode=='walking' and (activity.transfer_minutes or 0)>45:
                issues.append(dict(code='SCHEDULE_LONG_WALK',status='warn',subject_id=activity.id,
                    detail=f'{activity.id} 接驳步行约{activity.transfer_minutes}分钟，超出舒适建议；优先选择已查询的公共交通/出租车或更近的地点，保留景点与用餐。'))
    for target in targets:
        activities = [a for a in plan.activities if str(a.start.astimezone(TZ).date()) == target['date']]
        visits = [a for a in activities if visit_activity(a)]
        places = {a.location.strip() or a.title.strip() for a in visits}
        # A split morning/afternoon at the same venue is still one attraction.
        if len(places) < target['minimum_visits']:
            issues.append(dict(code='SCHEDULE_CONTENT_SPARSE', status='fail' if not places else 'warn', subject_id=target['date'],
                detail=f"{target['date']}约有{target['usable_minutes']}分钟可用游览窗口，安排{len(places)}个景点；系统参考目标为{target['minimum_visits']}个主要景点，可结合实际时间优化。交通、酒店休息和用餐不算景点。"))
        onsite = sum(max(0, int((a.end - a.start).total_seconds() / 60) - ((a.transfer_minutes or 0) + a.buffer_minutes if not a.transfer_before_start else 0)) for a in visits)
        if visits and target['minimum_visits'] and onsite < target['minimum_onsite_minutes']:
            issues.append(dict(code='SCHEDULE_VISIT_TOO_SHORT', status='warn', subject_id=target['date'],
                detail=f"{target['date']}扣除接驳后现场游览合计仅{onsite}分钟，不能把交通耗时当作游览；请补足合理现场停留，或换成更近的景点。"))
        meals = {meal_kind(a) for a in activities}
        for kind in target['meals']:
            if kind not in meals:
                name = '午餐' if kind == 'lunch' else '晚餐'
                issues.append(dict(code='SCHEDULE_MEAL_MISSING', status='fail' if meal_required(req,kind) else 'warn', subject_id=target['date'],
                    detail=f"{target['date']}在目的地的可用窗口覆盖{name}，但日程没有{name}安排；可在景点或酒店附近就餐，不需虚构餐馆或报价。"))
        days.append({**target, 'visit_count': len(places), 'onsite_minutes': onsite})
    if plan.time_skeleton.get('partial'):
        for issue in issues:
            issue['status']='unknown'
            issue['detail']='基础草案内容仍待补齐：'+issue['detail']
    return {'days': days, 'issues': issues, 'policy': 'relaxed_2_core_up_to_3_nearby'}
