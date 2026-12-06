"""Replay the saved overnight/early-return rail case deterministically without external calls."""
import argparse
from collections import Counter
from datetime import timedelta
import json
from pathlib import Path
import sys
from time import perf_counter

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))

from backend.app.contracts import Evidence,Plan
from backend.app.journey_time import TZ,normalize,round_trip,solve_with_fallback
from backend.app.loop import cost_category,guard_repair
from backend.app.planning_solver import TravelArc,solve_itinerary
from backend.app.validator import validate

FIXTURE=ROOT/'backend/tests/data/overnight_early_return.json'
SNAPSHOT_TIME='2026-11-19T00:00:00+00:00'
ROUTE_EVIDENCE_ID='simulation:complete-routes'


def load_plan(path):
    return Plan.model_validate(json.loads(path.read_text(encoding='utf-8'))['plan'])


def build_evidence(plan):
    refs={ref for item in [*plan.activities,*plan.costs] for ref in item.evidence_ids}
    refs.update(journey.evidence_id for journey in plan.rail_journeys)
    items=[]
    for ref in sorted(refs):
        journeys=[journey for journey in plan.rail_journeys if journey.evidence_id==ref]
        items.append(Evidence(id=ref,provider='saved-rail-snapshot' if journeys else 'saved-plan-reference',
            source_type='real' if journeys else 'estimate',queried_at=journeys[0].queried_at if journeys else SNAPSHOT_TIME,
            applicable_dates=[str(plan.requirements.departure),str(plan.requirements.returning)],
            values={'railway':{'journeys':[journey.model_dump(mode='json') for journey in journeys]}} if journeys else {},
            url=None))
    items.append(Evidence(id=ROUTE_EVIDENCE_ID,provider='offline-synthetic-route-generator',source_type='simulated',
        queried_at=SNAPSHOT_TIME,applicable_dates=[str(plan.requirements.departure),str(plan.requirements.returning)],
        values={'notice':'Complete same-city arcs are synthetic and only isolate schedule defects; they are not map measurements.'}))
    return items


def synthetic_routes(plan):
    legs={segment.id:segment for journey in plan.rail_journeys for segment in journey.segments}
    def endpoint(activity,exit=False):
        if activity.rail_segment_id in legs:
            leg=legs[activity.rail_segment_id];place=leg.to_station if exit else leg.from_station
            return place,next((city for city in ['青岛','保定','石家庄'] if place.startswith(city)),'')
        return activity.location,activity.city.removesuffix('市')
    routes=[]
    for before in plan.activities:
        for after in plan.activities:
            if before is after:continue
            start,city=endpoint(before,True);end,other=endpoint(after)
            if city and city==other:
                routes.append(TravelArc(before.id,after.id,0 if start.removesuffix('站')==end.removesuffix('站') else 45,
                    'estimate',(ROUTE_EVIDENCE_ID,),'driving',start,end))
    return routes


def issue_summary(report):
    return dict(status=report['status'],failures=dict(Counter(i['code'] for i in report['issues'] if i['status']=='fail')),
        unknowns=dict(Counter(i['code'] for i in report['issues'] if i['status']=='unknown')),
        total_cents=report['total_cents'],remaining_cents=report['remaining_cents'])


def compare_activities(before,after,*,reschedule_reason='按已保存车次建立连续时间骨架并重新求解'):
    old={activity.id:activity for activity in before.activities}
    new={activity.id:activity for activity in after.activities}
    deferred={activity.id:activity for activity in after.deferred_activities}
    changes={change['id']:change for change in after.time_skeleton.get('changes',[])}
    affected=[];preserved=[]
    for activity_id in sorted(set(old)|set(new)|set(deferred)):
        previous=old.get(activity_id);current=new.get(activity_id);later=deferred.get(activity_id)
        if previous and current and (previous.title,previous.location,previous.start,previous.end)==(
            current.title,current.location,current.start,current.end):
            preserved.append(dict(id=activity_id,title=current.title,start=current.start.isoformat(),end=current.end.isoformat(),fixed_time=current.fixed_time))
            continue
        if current:
            action='added' if not previous else 'rescheduled'
            reason=reschedule_reason if action=='rescheduled' else '依据铁路证据补入必要乘车活动'
        elif later:
            action='deferred';reason='接驳或资源条件未核实，未发布具体执行时间'
        else:
            action='removed';reason='重复活动或不再符合已确认条件'
        affected.append(dict(id=activity_id,title=(current or later or previous).title,action=action,reason=reason,
            before=None if not previous else dict(start=previous.start.isoformat(),end=previous.end.isoformat(),optional=previous.optional),
            after=None if not current else dict(start=current.start.isoformat(),end=current.end.isoformat(),optional=current.optional),
            skeleton_change=changes.get(activity_id)))
    return affected,preserved


def compare_early_return(original, minutes, limit, *, confirmed_visit=None):
    """Hold the previous day in place while repairing a same-day timetable change."""
    old = original.model_copy(deep=True)
    pair = round_trip(old.rail_journeys)
    if old.requirements.transport_mode != 'rail' or not pair:
        raise ValueError('需要有已排好的往返铁路方案')
    old_return = pair[1]
    first = old_return.segments[0]
    appointment = None
    if confirmed_visit:
        activity = next((a for a in old.activities if a.id == confirmed_visit), None)
        if activity is None or activity.rail_segment_id or not activity.location:
            raise ValueError('confirmed-visit 需要指定已有地点的普通活动 ID')
        activity.fixed_time = True
        activity.reservation = '已预约'
        activity.start = first.departure-timedelta(minutes=150)
        activity.end = activity.start+timedelta(minutes=30)
        old.requirements.hard_constraints = [*old.requirements.hard_constraints,
            f'已预约{activity.location}固定时段 {activity.start:%m-%d %H:%M}—{activity.end:%H:%M}']
        appointment = dict(id=activity.id, title=activity.title, start=activity.start.isoformat(), end=activity.end.isoformat())
        old = solve_itinerary(old,old.requirements,synthetic_routes(normalize(old,old.requirements)),
                              deterministic_time_limit=limit)

    req = old.requirements
    delta = timedelta(minutes=minutes)
    departure = first.departure - delta
    if departure.astimezone(TZ).date() != first.departure.astimezone(TZ).date() or departure <= pair[0].segments[-1].arrival:
        raise ValueError('此回放只比较同日提前且晚于去程抵达的返程')
    old_report = validate(old, req, build_evidence(old))
    if old_report['status'] == 'fail':
        raise ValueError('原路书有硬约束冲突，无法作为成对变更实验的起点')

    candidate = old.model_copy(deep=True)
    replacement_id = 'simulation:advanced-return'
    new_return = next(j for j in candidate.rail_journeys if j.id == old_return.id)
    new_return.evidence_id = replacement_id
    new_return.segments[0].departure = departure
    new_return.segments[0].arrival -= delta
    changed_leg = next(a for a in candidate.activities if a.rail_segment_id == first.id)
    changed_leg.evidence_ids = list(dict.fromkeys(
        replacement_id if ref == old_return.evidence_id else ref for ref in changed_leg.evidence_ids
    ))
    for cost in candidate.costs:
        if cost_category(cost) == 'rail':
            cost.evidence_ids = list(dict.fromkeys([*cost.evidence_ids, replacement_id]))
            if cost.unit_cents is not None:
                cost.reliability = 'estimate'
    evidence = build_evidence(candidate)
    for item in evidence:
        if item.id == replacement_id:
            item.provider = 'offline-simulated-timetable-change'
            item.source_type = 'simulated'
    last_day = first.departure.astimezone(TZ).date()
    slots = {a.id: (a.start, a.end) for a in old.activities
             if not a.rail_segment_id and a.end.astimezone(TZ).date() < last_day}
    routes = synthetic_routes(normalize(candidate, req))
    strategies = {}
    for name, locks in (('full_reschedule', {}), ('preserve_prior_days', slots)):
        started = perf_counter()
        plan = solve_itinerary(candidate, req, routes, deterministic_time_limit=limit, preserved_slots=locks)
        seconds = round(perf_counter() - started, 4)
        report = guard_repair(plan, old.model_dump(mode='json'), validate(plan, req, evidence))
        usable = plan.computation['status'] in ('FEASIBLE','OPTIMAL') and report['status']!='fail'
        changed, kept = compare_activities(old, plan, reschedule_reason='返程时刻变更后，重新计算活动或接驳时间') if usable else ([], [])
        strategies[name] = dict(solver_status=plan.computation['status'], validation=issue_summary(report),
            solver_wall_seconds=seconds, changed=changed, preserved=kept, issues=report['issues'],
            usable_for_comparison=usable,
            schedule=[dict(id=a.id,title=a.title,start=a.start.isoformat(),end=a.end.isoformat(),
                           location=a.location,transfer_minutes=a.transfer_minutes,buffer_minutes=a.buffer_minutes,
                           transfer_predecessor_id=a.transfer_predecessor_id,evidence_ids=a.evidence_ids)
                      for a in plan.activities] if usable else [])
    local = strategies['preserve_prior_days']
    full = strategies['full_reschedule']
    selected = ('preserve_prior_days' if local['usable_for_comparison'] and
                (not full['usable_for_comparison'] or local['validation']['total_cents'] <= full['validation']['total_cents'])
                else 'full_reschedule' if full['usable_for_comparison'] else None)
    return dict(scope='offline_paired_simulation', external_calls=0,
        provenance='原铁路来自历史快照，首段返程提前、路线和沿用费用为对照实验设定。',
        deterministic_time_limit=limit, old_departure=first.departure.isoformat(),
        new_departure=departure.isoformat(),
        latest_station_arrival=(departure-timedelta(minutes=changed_leg.buffer_minutes)).isoformat(),
        previous_day_slot_ids=sorted(slots), confirmed_visit=appointment,
        old_validation=issue_summary(old_report), strategies=strategies, selected_strategy=selected)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',type=Path,default=FIXTURE)
    parser.add_argument('--output',type=Path)
    parser.add_argument('--deterministic-time-limit',type=float,default=4)
    parser.add_argument('--compare-advance',type=int,help='用原回放的可行路书对比返程提前后全程与局部重排（分钟）')
    parser.add_argument('--confirmed-visit',help='成对实验中为指定活动加入合成的返程日固定预约')
    args=parser.parse_args()
    if args.deterministic_time_limit<=0:parser.error('deterministic-time-limit 必须为正数')
    if args.compare_advance is not None and args.compare_advance<=0:parser.error('compare-advance 必须为正数')
    if args.confirmed_visit and args.compare_advance is None:parser.error('confirmed-visit 需要与 compare-advance 一起使用')
    if args.output is None:
        name = ('rail-advance-appointment.json' if args.confirmed_visit else
                'rail-advance-comparison.json' if args.compare_advance is not None else 'replay.json')
        args.output = ROOT/'artifacts/finals'/name
    before=load_plan(args.input);req=before.requirements;evidence=build_evidence(before)
    before_report=validate(before,req,evidence)
    normalized=normalize(before,req)
    after=solve_with_fallback(normalized,req,synthetic_routes(normalized),deterministic_time_limit=args.deterministic_time_limit)
    if args.compare_advance is not None:
        try:
            comparison=compare_early_return(after,args.compare_advance,args.deterministic_time_limit,
                confirmed_visit=args.confirmed_visit)
        except ValueError as exc:
            parser.error(str(exc))
        args.output.parent.mkdir(parents=True,exist_ok=True)
        args.output.write_text(json.dumps(comparison,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps(dict(output=str(args.output),selected_strategy=comparison['selected_strategy'],
            old_departure=comparison['old_departure'],new_departure=comparison['new_departure'],
            strategies={name:dict(solver_status=value['solver_status'],validation=value['validation']['status'],
                preserved=len(value['preserved']),wall_seconds=value['solver_wall_seconds'])
                for name,value in comparison['strategies'].items()}),ensure_ascii=False))
        return 0
    after_report=validate(after,req,evidence)
    affected,preserved=compare_activities(before,after)
    return_journey=next(journey for journey in after.rail_journeys if journey.direction=='return' and journey.recommended)
    return_leg=return_journey.segments[0]
    return_activity=next(activity for activity in after.activities if activity.rail_segment_id==return_leg.id)
    latest_station_arrival=return_activity.start-timedelta(minutes=return_activity.buffer_minutes)
    unknowns=list(dict.fromkeys([*after.unknowns,*[i['detail'] for i in after_report['issues'] if i['status']=='unknown'],
        *[f"{item['title']}：{item['reason']}" for item in after.time_skeleton.get('pending_actions',[])]]))
    after_data=after.model_dump(mode='json')
    for attempt in after_data.get('computation',{}).get('attempts',[]):attempt.pop('wall_seconds',None)
    result=dict(
        case_id='overnight-arrival-early-return-replay',
        scope='offline_replay',external_calls=0,source_database_modified=False,
        replay_config=dict(deterministic_time_limit=args.deterministic_time_limit),
        provenance=json.loads(args.input.read_text(encoding='utf-8')).get('provenance'),
        change=dict(kind='simulated_early_return_constraint',station=f'{return_leg.from_station}→{return_leg.to_station}',
            train_code=return_leg.train_code,return_departure=return_leg.departure.isoformat(),
            prior_verified_return_departure=None,
            notice='旧方案没有可核实的较早返程车次，因此不补造旧车次；仅模拟用户确认采用快照中的早班返程条件。'),
        time_window=dict(arrival=after.time_skeleton.get('arrival'),leaving=after.time_skeleton.get('leaving'),
            latest_station_arrival=latest_station_arrival.isoformat(),entry_buffer_minutes=return_activity.buffer_minutes,
            lodging_nights=after.time_skeleton.get('lodging_nights')),
        solver_status=after.computation.get('status'),
        summary=dict(before=issue_summary(before_report),after=issue_summary(after_report),
            affected_count=len(affected),preserved_count=len(preserved),
            affected_actions=dict(Counter(item['action'] for item in affected))),
        affected_activities=affected,preserved_activities=preserved,
        validation=dict(before=before_report,after=after_report),unknowns=unknowns,
        evidence=[dict(id=item.id,provider=item.provider,source_type=item.source_type,queried_at=item.queried_at,
            applicable_dates=item.applicable_dates) for item in evidence],
        route_source=dict(kind='synthetic_complete_same_city_arcs',evidence_id=ROUTE_EVIDENCE_ID,
            notice='合成路线仅用于隔离排程缺陷，不是地图实测，也不代表真实接驳时长。'),
        timing_note='为保证证据文件可复现，使用 CP-SAT 确定性搜索预算，并移除实际耗时 wall_seconds；任务时间与约束保持不变。',
        before_plan=before.model_dump(mode='json'),after_plan=after_data)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(dict(output=str(args.output),case_id=result['case_id'],external_calls=0,solver_status=result['solver_status'],**result['summary']),ensure_ascii=False))
    return 1 if any(issue['status']=='fail' for issue in after_report['issues']) else 0


if __name__=='__main__':
    raise SystemExit(main())
