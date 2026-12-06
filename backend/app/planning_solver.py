"""Integer-minute itinerary constraints. No model calls or external I/O."""
from dataclasses import asdict, dataclass
from datetime import datetime, time, timedelta, timezone
import hashlib
import json
import math
import re

from ortools.sat.python import cp_model

from .contracts import Plan, Requirements, TransportLeg
from .quality import required_activity
from .timing import PLANNED_LOGISTICS, STATION_ENTRY, movable_logistics, temporal_anchor, align_rail_waits, rail_waits, boarding_links, alighting_links
from .validator import cost_quantity

ENGINE = 'ortools-cp-sat'
TZ = timezone(timedelta(hours=8))


@dataclass(frozen=True)
class TravelArc:
    from_id: str
    to_id: str
    minutes: int
    reliability: str = 'estimate'
    evidence_ids: tuple[str, ...] = ()
    mode: str = 'driving'
    origin: str = ''
    destination: str = ''


def calculate_budget(plan: Plan, req: Requirements):
    """Unknown prices stay unknown; quantities are derived from confirmed inputs."""
    rows = []
    for cost in plan.costs:
        quantity = cost_quantity(cost.basis, req,plan.rail_journeys)
        rows.append(dict(id=cost.id, label=cost.label, quantity=quantity,
                         unit_cents=cost.unit_cents,
                         total_cents=None if cost.unit_cents is None else quantity * cost.unit_cents,
                         reliability=cost.reliability, evidence_ids=cost.evidence_ids))
    total = sum(row['total_cents'] for row in rows if row['total_cents'] is not None)
    return dict(rows=rows, total_cents=total, budget_cents=req.budget_cents,
                overrun_cents=max(0, total - req.budget_cents),
                unknown_cost_ids=[row['id'] for row in rows if row['total_cents'] is None],
                complete=all(row['total_cents'] is not None for row in rows))


def schedule_digest(plan):
    """Bind the calculation to all scheduling inputs and selected output numbers."""
    fields = ('id', 'title', 'reservation', 'start', 'end', 'location', 'city', 'travel_mode', 'transfer_minutes',
              'buffer_minutes', 'includes_transfer', 'transfer_before_start',
              'transfer_predecessor_id', 'origin_location', 'destination_location',
              'rail_segment_id', 'driving_journey_id', 'fixed_time', 'optional', 'min_duration_minutes', 'visit_windows', 'place_reference')
    data = plan.model_dump(mode='json')
    payload = dict(requirements=data['requirements'], rail_journeys=data['rail_journeys'],
                   driving_journeys=data['driving_journeys'],
                   activities=[{key:row[key] for key in fields} for row in data['activities']],
                   costs=data['costs'])
    if plan.time_skeleton:payload['time_skeleton']=data['time_skeleton']
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def observed_arcs(plan):
    """A model estimate is usable only for the predecessor it actually described."""
    arcs = {}
    ordered = sorted(plan.activities, key=lambda item:item.start)
    for before, after in zip(ordered, ordered[1:]):
        if before.end.date() != after.start.date():
            continue
        if after.transfer_predecessor_id and after.transfer_predecessor_id != before.id:
            continue
        if (plan.budget_preflight and before.location and after.location and before.location!=after.location
            and (after.transfer_reliability!='real' or not after.evidence_ids)):
            continue
        if (after.transfer_minutes==0 and before.location and after.location
            and before.location!=after.location and not (before.rail_segment_id or before.driving_journey_id)):
            continue
        if after.transfer_minutes is not None:
            arcs[before.id, after.id] = TravelArc(before.id, after.id, after.transfer_minutes,
                after.transfer_reliability, tuple(after.evidence_ids), after.travel_mode,
                after.origin_location or before.location, after.destination_location or after.location)
    return arcs


def _service_duration(activity):
    from .timing import pure_transfer
    old = max(1, math.ceil((activity.end - activity.start).total_seconds() / 60))
    if temporal_anchor(activity):
        return old, old
    if pure_transfer(activity) and activity.constraint_source=='model':return 1,1
    # Separate venue time from travel already included in an old display block.
    included = not activity.transfer_before_start
    desired = max(1, old - ((activity.transfer_minutes or 0) + activity.buffer_minutes if included else 0))
    if STATION_ENTRY.search(activity.title):
        minimum = activity.min_duration_minutes or 20
        return minimum, max(minimum, min(desired, 60))
    pure_transfer = bool(movable_logistics(activity) or re.search(r'接驳|拼车|打车|乘车|乘地铁|站至|站到|^前往|^出站',activity.title))
    if activity.includes_transfer and pure_transfer:
        minimum = activity.min_duration_minutes or (15 if PLANNED_LOGISTICS.search(activity.title) else 0)
        return minimum, max(minimum, min(desired, 30))
    minimum = activity.min_duration_minutes or max(30, math.ceil(desired * .6))
    return minimum, max(minimum, desired)


def _disconnected_required(days,arcs,req):
    """Prove missing connectivity separately from an impossible time arrangement."""
    disconnected=[]
    for day,group in days.items():
        remaining={a.id for a in group}
        required={a.id for a in group if temporal_anchor(a) or movable_logistics(a) or required_activity(a,req)}
        components=[]
        while remaining:
            reached={next(iter(remaining))};front=list(reached)
            while front:
                current=front.pop()
                neighbors={key for key in remaining if (current,key) in arcs or (key,current) in arcs}-reached
                reached.update(neighbors);front.extend(neighbors)
            remaining-=reached
            if reached&required:components.append(reached)
        if len(components)>1:
            disconnected.append(str(day))
    return disconnected


def solve_itinerary(plan: Plan, req: Requirements, routes=(), *, time_limit=2.0,
                    deterministic_time_limit=None, preserved_slots=None):
    """Search original-day orders; another day/place is an explicit agent replan.

    First try the user's budget, then the configured reference allowance. If neither
    can be met, still return a valid time arrangement and a request for alternatives.
    UNKNOWN is a search limit, never a proof of infeasibility.
    """
    from .journey_time import normalize,bounds,nearby_arcs,meal_kind
    preserved_slots = preserved_slots or {}
    from .planning_candidates import planning_view,remember_candidates
    original = normalize(planning_view(plan),req)
    align_rail_waits(original)
    arcs = observed_arcs(original)
    if original.time_skeleton:routes=nearby_arcs(original,routes)
    supplied = {(arc.from_id, arc.to_id):arc for arc in routes}
    arcs.update(supplied)
    ordered = sorted(original.activities, key=lambda item:item.start)
    issues = []
    if not ordered or len({a.id for a in ordered}) != len(ordered):
        issues.append(dict(code='SCHEDULE_INPUT_INVALID', detail='候选活动为空或活动编号重复'))
    for a in ordered:
        if a.start.utcoffset() is None or a.end.utcoffset() is None or a.end <= a.start:
            issues.append(dict(code='SCHEDULE_INPUT_INVALID', activity_id=a.id, detail=f'「{a.title}」的时间或时区无效'))
    if issues:
        original.computation = dict(engine=ENGINE, status='MODEL_INVALID', issues=issues,
                                    budget=calculate_budget(original, req))
        return original
    # Keep verified train times authoritative, including conditional candidates.
    legs = {s.id:s for journey in original.rail_journeys for s in journey.segments}
    for a in ordered:
        if a.rail_segment_id in legs:
            leg = legs[a.rail_segment_id]
            a.start, a.end = leg.departure, leg.arrival
    if original.time_skeleton:
        from .timing import station_key
        for before in ordered:
            for after in ordered:
                if before is after:continue
                first=legs.get(before.rail_segment_id);second=legs.get(after.rail_segment_id)
                origin=first.to_station if first else before.location
                destination=second.from_station if second else after.location
                if (first or second) and origin and station_key(origin)==station_key(destination):
                    refs=tuple(dict.fromkeys([*before.evidence_ids,*after.evidence_ids]))
                    arcs[before.id,after.id]=TravelArc(before.id,after.id,0,'real',refs,
                        after.travel_mode,origin.removesuffix('站')+'站',destination.removesuffix('站')+'站')
    ordered.sort(key=lambda a:a.start)
    waits=rail_waits(original)
    boarding = boarding_links(original,include_transfers=True)
    alighting = alighting_links(original)
    epoch = datetime.combine(req.departure, time.min, TZ)
    horizon = ((req.returning-req.departure).days+1)*1440
    minute = lambda dt:round((dt.astimezone(TZ)-epoch).total_seconds()/60)
    days = {}
    for a in ordered:
        day = min(req.returning, max(req.departure, a.start.astimezone(TZ).date()))
        days.setdefault(day, []).append(a)
    if original.time_skeleton and req.transport_mode!='driving':
        # A night train is one interval, not disconnected calendar-day graphs.
        days={req.departure:ordered}
    missing = []
    for day, group in days.items():
        for before in group:
            for after in group:
                if before is after or (before.id, after.id) in arcs:
                    continue
                # Same named venue in the same city needs no inter-venue leg.
                if before.location and before.location == after.location and before.city == after.city and not before.rail_segment_id:
                    arcs[before.id,after.id] = TravelArc(before.id,after.id,0,'estimate',(),after.travel_mode,before.location,after.location)
                else:
                    # Report the places a route would actually connect: a rail
                    # arrival exits at its destination station, not its origin.
                    first=legs.get(before.rail_segment_id);second=legs.get(after.rail_segment_id)
                    origin=first.to_station if first else before.location
                    destination=second.from_station if second else after.location
                    missing.append(dict(from_id=before.id, to_id=after.id, origin=origin, destination=destination))

    from .acceptance import budget_allowance
    disconnected_days=_disconnected_required(days,arcs,req)
    attempts = []
    for budget_cap in dict.fromkeys((req.budget_cents, req.budget_cents+budget_allowance(req), None)):
        model = cp_model.CpModel()
        starts, ends, durations, services, present, intervals = {}, {}, {}, {}, {}, []
        assumptions = {}
        objective, travel_terms = [], []
        meal_choices={}
        visit_choices={}
        preference_gaps=[]
        incoming = {a.id:[] for a in ordered}

        def assume(label):
            flag = model.new_bool_var('rule_'+str(len(assumptions)))
            assumptions[flag.index] = label
            model.add_assumption(flag)
            return flag

        for index, a in enumerate(ordered):
            key = a.id
            mandatory = temporal_anchor(a) or movable_logistics(a) or required_activity(a,req) or key in preserved_slots
            p = present[key] = model.new_bool_var('selected_'+str(index))
            if mandatory:
                model.add(p == 1).only_enforce_if(assume(f'必须保留「{a.title}」'))
            starts[key] = model.new_int_var(0, horizon, 'start_'+str(index))
            ends[key] = model.new_int_var(0, horizon, 'end_'+str(index))
            minimum, desired = _service_duration(a)
            services[key] = model.new_int_var(minimum, desired, 'visit_'+str(index))
            durations[key] = model.new_int_var(1, horizon, 'duration_'+str(index))
            model.add(ends[key] == starts[key]+durations[key])
            intervals.append(model.new_optional_interval_var(starts[key],durations[key],ends[key],p,'block_'+str(index)))
            if temporal_anchor(a):
                fixed = assume(f'「{a.title}」固定为 {a.start:%m-%d %H:%M}—{a.end:%H:%M}')
                model.add(starts[key] == minute(a.start)).only_enforce_if([p,fixed])
                model.add(ends[key] == minute(a.end)).only_enforce_if([p,fixed])
                model.add(durations[key] == desired)
            else:
                day = min(req.returning,max(req.departure,a.start.astimezone(TZ).date()))
                offset = (day-req.departure).days*1440
                # Logistics can occur around early/late real trains; visits use daytime.
                left,right = (0,1440) if movable_logistics(a) else (7*60,22*60)
                if original.time_skeleton:
                    choices=[]
                    for n,(opens,closes) in enumerate(bounds(a,req,original.rail_journeys,original.driving_journeys)):
                        choice=model.new_bool_var(f'stay_window_{index}_{n}')
                        model.add(starts[key]>=minute(opens)).only_enforce_if(choice)
                        model.add(ends[key]<=minute(closes)).only_enforce_if(choice)
                        choices.append(choice)
                        if meal_kind(a):meal_choices.setdefault((opens.date(),meal_kind(a)),[]).append(choice)
                        from .itinerary_policy import visit_activity
                        if visit_activity(a):
                            visit_choices.setdefault((str(opens.date()),a.location or a.title),[]).append(choice)
                    model.add(sum(choices)==p)
                else:
                    model.add(starts[key] >= offset+left).only_enforce_if(p)
                    model.add(ends[key] <= offset+right).only_enforce_if(p)
                if not a.includes_transfer:
                    model.add(durations[key] == services[key])
                for journey in original.rail_journeys:
                    if original.time_skeleton:break
                    if not journey.recommended or not journey.segments:
                        continue
                    first,last = journey.segments[0],journey.segments[-1]
                    if a.id in waits:continue
                    origin_side = req.origin!=req.destination and bool(a.city and a.city.removesuffix('市')==req.origin.removesuffix('市') or a.location.startswith(req.origin))
                    if journey.direction=='outbound' and first.departure.date()==day and origin_side:
                        model.add(ends[key]<=minute(first.departure)).only_enforce_if(p)
                    if journey.direction == 'outbound' and last.arrival.date() == day:
                        # Outbound preparations belong before departure, destination visits after arrival.
                        old_before_departure = origin_side or movable_logistics(a) and a.start <= first.departure
                        if not old_before_departure:
                            model.add(starts[key] >= minute(last.arrival)).only_enforce_if(p)
                    if journey.direction == 'return' and first.departure.date() == day:
                        if origin_side:
                            model.add(starts[key]>=minute(last.arrival)).only_enforce_if(p)
                        elif a.start < last.arrival or not movable_logistics(a):
                            model.add(ends[key] <= minute(first.departure)).only_enforce_if(p)
                if key in waits:
                    before,after=waits[key]
                    model.add(starts[key]>=minute(before.end)).only_enforce_if(p)
                    model.add(ends[key]<=minute(after.start)).only_enforce_if(p)
                if a.visit_windows:
                    options = []
                    window_rule = assume(f'「{a.title}」必须在已提供的开放时间内完成游览')
                    for n, window in enumerate(a.visit_windows):
                        choice = model.new_bool_var(f'window_{index}_{n}')
                        model.add(starts[key] >= minute(window.opens)).only_enforce_if([choice,window_rule])
                        model.add(ends[key] <= minute(window.closes)).only_enforce_if([choice,window_rule])
                        options.append(choice)
                    model.add(sum(options)==p)
            if key in preserved_slots:
                start, end = preserved_slots[key]
                preserve = assume(f'保留「{a.title}」的原时段')
                model.add(starts[key] == minute(start)).only_enforce_if([p, preserve])
                model.add(ends[key] == minute(end)).only_enforce_if([p, preserve])
            shift = model.new_int_var(0,horizon*2,'shift_'+str(index))
            model.add_abs_equality(shift,starts[key]-min(horizon,max(0,minute(a.start))))
            penalty = model.new_int_var(0,horizon*2,'selected_shift_'+str(index))
            model.add(penalty == shift).only_enforce_if(p)
            model.add(penalty == 0).only_enforce_if(p.Not())
            objective.extend([penalty,5*(desired-services[key])])
        model.add_no_overlap(intervals)
        from .itinerary_policy import content_targets,meal_required
        required_meals={(target['date'],kind) for target in content_targets(req,original.time_skeleton)
                        for kind in target['meals']}
        for (day,kind),choices in meal_choices.items():
            model.add(sum(choices)<=1)
            if (str(day),kind) in required_meals:
                meal_gap=model.new_bool_var(f'missing_meal_{day}_{kind}')
                model.add(sum(choices)+meal_gap==1)
                preference_gaps.append(meal_gap)
                if meal_required(req,kind):
                    model.add(meal_gap==0).only_enforce_if(assume(f'{day}必须保留{kind}安排'))
        available_meals={(str(day),kind) for day,kind in meal_choices}
        for day,kind in sorted(required_meals-available_meals):
            if meal_required(req,kind):
                model.add(False).only_enforce_if(assume(f'{day}明确要求的{kind}缺少候选'))
            preference_gaps.append(1)
        visits_by_day={}
        for (day,place),choices in visit_choices.items():
            visited=model.new_bool_var(f'visited_{len(visits_by_day)}_{len(choices)}_{len(preference_gaps)}_{place}')
            model.add_max_equality(visited,choices)
            visits_by_day.setdefault(day,[]).append(visited)
        for target in content_targets(req,original.time_skeleton):
            gap=model.new_int_var(0,target['minimum_visits'],'visit_gap_'+target['date'])
            model.add(gap>=target['minimum_visits']-sum(visits_by_day.get(target['date'],[])))
            preference_gaps.append(gap)
        if original.time_skeleton:
            checkins=[a for a in ordered if not a.rail_segment_id and re.search('办理入住|酒店入住|入住酒店',a.title)]
            checkouts=[a for a in ordered if not a.rail_segment_id and re.search('退房|取行李',a.title)]
            for checkin in checkins:
                for deposit in ordered:
                    if deposit.id!=checkin.id and deposit.location==checkin.location and '寄存行李' in deposit.title:
                        model.add(ends[deposit.id]<=starts[checkin.id]).only_enforce_if([present[deposit.id],present[checkin.id]])
                for checkout in checkouts:
                    if checkin.location and checkin.location==checkout.location:
                        model.add(ends[checkin.id]<=starts[checkout.id]).only_enforce_if([present[checkin.id],present[checkout.id]])
                for rest in ordered:
                    if rest.id!=checkin.id and rest.location==checkin.location and re.search('午休|休息|整理行李',rest.title):
                        model.add(starts[rest.id]>=ends[checkin.id]).only_enforce_if([present[checkin.id],present[rest.id]])
        day_firsts,day_lasts = {},{}
        for day, group in days.items():
            day_arcs = []
            day_firsts[day],day_lasts[day]=[],[]
            overnight = next((a for a in reversed(ordered) if temporal_anchor(a) and a.start.date()<day and a.end.date()==day),None)
            # At least one meaningful time block on every date with candidates.
            model.add(sum(present[a.id] for a in group)>=1).only_enforce_if(assume(f'{day}需要保留当日安排'))
            for i, a in enumerate(group,1):
                key = a.id
                day_arcs.append((i,i,present[key].Not()))
                first = model.new_bool_var(f'first_{day}_{i}')
                last = model.new_bool_var(f'last_{day}_{i}')
                if key in boarding:
                    model.add(last == 0)
                day_firsts[day].append((a,first));day_lasts[day].append((a,last))
                day_arcs.extend([(0,i,first),(i,0,last)])
                initial_arc=arcs.get((overnight.id,a.id)) if overnight else None
                initial_minutes=initial_arc.minutes if initial_arc else a.transfer_minutes or 0
                if overnight and not initial_arc:
                    model.add(first==0)
                elif overnight and not temporal_anchor(a):
                    model.add(starts[key]>=minute(overnight.end)+(0 if a.includes_transfer else initial_minutes+a.buffer_minutes)).only_enforce_if(first)
                if a.includes_transfer and not temporal_anchor(a):
                    model.add(durations[key] == services[key]+initial_minutes+a.buffer_minutes).only_enforce_if(first)
                incoming[key].append((first,initial_arc))
                if key in alighting:model.add(first==0)
                if not temporal_anchor(a) and not a.includes_transfer:
                    offset = (day-req.departure).days*1440
                    left = 0 if movable_logistics(a) else 7*60
                    if not original.time_skeleton:
                        model.add(starts[key]>=offset+left+initial_minutes+a.buffer_minutes).only_enforce_if(first)
                for j, b in enumerate(group,1):
                    if i == j:
                        continue
                    if key in boarding and b.id != boarding[key] and boarding.get(b.id) != boarding[key]:
                        continue
                    if b.id in alighting and key!=alighting[b.id] and alighting.get(key)!=alighting[b.id]:
                        continue
                    arc = arcs.get((a.id,b.id))
                    if arc is None or arc.minutes < 0:
                        continue
                    edge = model.new_bool_var(f'edge_{day}_{i}_{j}')
                    day_arcs.append((i,j,edge))
                    if b.includes_transfer and not temporal_anchor(b):
                        model.add(starts[b.id]>=ends[a.id]).only_enforce_if(edge)
                        model.add(durations[b.id]==services[b.id]+arc.minutes+b.buffer_minutes).only_enforce_if(edge)
                    else:
                        model.add(starts[b.id]>=ends[a.id]+arc.minutes+b.buffer_minutes).only_enforce_if(edge)
                    incoming.setdefault(b.id,[]).append((edge,arc))
                    travel_terms.append(arc.minutes*edge)
            model.add_circuit(day_arcs)
        for before_day,after_day in zip(sorted(days),sorted(days)[1:]):
            for before,last in day_lasts[before_day]:
                for after,first in day_firsts[after_day]:
                    gap=0 if after.includes_transfer and not temporal_anchor(after) else (after.transfer_minutes or 0)+after.buffer_minutes
                    model.add(starts[after.id]>=ends[before.id]+gap).only_enforce_if([last,first])
        # Do not silently reorder luggage pickup, station transfers and check-in chains.
        for index,a in enumerate(ordered):
            if not movable_logistics(a):
                continue
            next_anchor = next((b for b in ordered[index+1:] if temporal_anchor(b) and b.start.date()==a.start.date()),None)
            if next_anchor:
                model.add(ends[a.id]<=starts[next_anchor.id]).only_enforce_if([present[a.id],present[next_anchor.id]])
            next_logistic = next((b for b in ordered[index+1:] if movable_logistics(b) and b.start.date()==a.start.date()),None)
            if next_logistic:
                model.add(ends[a.id]<=starts[next_logistic.id]).only_enforce_if([present[a.id],present[next_logistic.id]])
        budget_terms, variable_costs, charged = [], [], {}
        for cost in original.costs:
            valid_links = set(cost.activity_ids) & present.keys()
            # Only explicitly linked optional attraction charges may disappear.
            if valid_links and cost.category in ('tickets','other') and valid_links==set(cost.activity_ids):
                active = model.new_bool_var('charge_'+cost.id)
                model.add_max_equality(active,[present[key] for key in valid_links])
            else:
                active = 1
            charged[cost.id] = active
            if cost.unit_cents is not None:
                amount = cost.unit_cents*cost_quantity(cost.basis,req,original.rail_journeys)*active
                budget_terms.append(amount)
                if cost.unit_cents and not isinstance(active,int):
                    variable_costs.append(amount)
        if budget_cap is not None:
            model.add(sum(budget_terms)<=budget_cap).only_enforce_if(assume(f'已列费用总额不得超过 ¥{budget_cap/100:.2f}'))
        # Break price ties by retaining visits and limiting travel and disruption.
        keep_weight = horizon*(len(ordered)+1)*100+1
        quality_objective = sum(objective)+10*sum(travel_terms)-keep_weight*sum(present.values())
        quality_objective+=keep_weight*(len(ordered)+1)*sum(preference_gaps)
        # Within the cap, retain useful activities before chasing a lower price.
        # Minimizing optional ticket prices first can otherwise delete every paid visit.
        minimize_first = bool(original.budget_preflight and variable_costs and budget_cap is None)
        model.minimize(sum(variable_costs) if minimize_first else quality_objective)
        solver = cp_model.CpSolver()
        if deterministic_time_limit is None:solver.parameters.max_time_in_seconds = time_limit
        else:solver.parameters.max_deterministic_time = deterministic_time_limit
        solver.parameters.num_search_workers = 1
        solver.parameters.random_seed = 0
        status = solver.solve(model)
        first_pass = solver.status_name(status)
        spent = solver.wall_time
        search_spent = spent if deterministic_time_limit is None else solver.deterministic_time
        search_limit = time_limit if deterministic_time_limit is None else deterministic_time_limit
        if minimize_first and status in (cp_model.FEASIBLE,cp_model.OPTIMAL) and search_limit-search_spent>=0.1:
            # Optimize the route only among schedules at the best amount found.
            model.add(sum(variable_costs)==solver.value(sum(variable_costs)))
            model.minimize(quality_objective)
            tie_solver = cp_model.CpSolver()
            tie_solver.parameters.num_search_workers = 1
            tie_solver.parameters.random_seed = 0
            remaining = search_limit-search_spent
            if deterministic_time_limit is None:tie_solver.parameters.max_time_in_seconds = remaining
            else:tie_solver.parameters.max_deterministic_time = remaining
            tie_status = tie_solver.solve(model)
            spent += tie_solver.wall_time
            if tie_status in (cp_model.FEASIBLE,cp_model.OPTIMAL):
                solver, status = tie_solver, tie_status
                if first_pass=='FEASIBLE':status=cp_model.FEASIBLE
        name = solver.status_name(status)
        conflicts = [assumptions[index] for index in solver.sufficient_assumptions_for_infeasibility()] if status == cp_model.INFEASIBLE else []
        attempts.append(dict(status=name,budget_cap_cents=budget_cap,conflicts=conflicts,wall_seconds=round(spent,4),
                             price_first=minimize_first))
        if status not in (cp_model.FEASIBLE,cp_model.OPTIMAL):
            if status == cp_model.INFEASIBLE and budget_cap is not None:
                continue
            result = original.model_copy(deep=True)
            missing_data=status==cp_model.INFEASIBLE and bool(disconnected_days)
            consecutive={(a.id,b.id) for a,b in zip(ordered,ordered[1:]) if a.end.date()==b.start.date()}
            needed=[row for row in missing if (row['from_id'],row['to_id']) in consecutive]
            gaps=[f'{row["origin"] or row["from_id"]} → {row["destination"] or row["to_id"]}' for row in (needed or missing)[:3]]
            result.computation = dict(engine=ENGINE,status=name,attempts=attempts,
                issues=[dict(code='SCHEDULE_DATA_MISSING' if missing_data else 'SCHEDULE_INFEASIBLE' if status==cp_model.INFEASIBLE else 'SCHEDULE_SEARCH_LIMIT' if status==cp_model.UNKNOWN else 'SCHEDULE_INPUT_INVALID',
                             detail=('必保留活动之间缺少可用路线，需查询具体地点或提出有路线支持的替代项：'+'；'.join(gaps)) if missing_data else '；'.join(conflicts) or ('在求解时限内尚未找到可行安排，需要继续搜索或补充候选' if status==cp_model.UNKNOWN else solver.solution_info()))],
                missing_routes=missing,budget=calculate_budget(result,req))
            return result
        result = original.model_copy(deep=True)
        remember_candidates(result,original)
        selected = {key for key,p in present.items() if solver.value(p)}
        result.activities = [a for a in result.activities if a.id in selected]
        removed = [a for a in original.activities if a.id not in selected]
        result.deferred_activities = list({a.id:a for a in [*result.deferred_activities,*removed]}.values())
        used_routes = []
        for a in result.activities:
            a.start = epoch+timedelta(minutes=solver.value(starts[a.id]))
            a.end = epoch+timedelta(minutes=solver.value(ends[a.id]))
            a.time_label = ''
            if original.time_skeleton and not temporal_anchor(a) and not movable_logistics(a):
                a.time_label=('上午' if a.start.hour<12 else '下午' if a.start.hour<18 else '晚上')+'参考时段'
            a.transfer_before_start = not a.includes_transfer or temporal_anchor(a)
            edge,arc = next((edge,arc) for edge,arc in incoming[a.id] if solver.value(edge))
            if arc:
                a.transfer_minutes,a.transfer_reliability = arc.minutes,arc.reliability
                a.transfer_predecessor_id = arc.from_id
                a.origin_location,a.destination_location = arc.origin,arc.destination
                a.travel_mode = arc.mode
                a.evidence_ids = list(dict.fromkeys([*a.evidence_ids,*arc.evidence_ids]))
                a.transportation = f'{arc.origin or "前项地点"} → {arc.destination or a.location or "本项地点"}；'+{'walking':'步行','driving':'驾车/出租车','transit':'公共交通'}[arc.mode]+f'约 {arc.minutes} 分钟，另留 {a.buffer_minutes} 分钟缓冲。'+('同城近距离规划估算，非地图实测，现场按可用路线调整。' if arc.reliability=='estimate' and arc.origin!=arc.destination else '')
                if a.rail_segment_id in legs:
                    leg=legs[a.rail_segment_id]
                    a.transportation=f'乘坐{leg.train_code}从{leg.from_station}至{leg.to_station}。乘车前衔接：'+a.transportation
                used_routes.append(asdict(arc))
            else:
                a.transfer_predecessor_id = None
        result.activities.sort(key=lambda a:a.start)
        result.costs = [c.model_copy(update={'quantity':cost_quantity(c.basis,req,result.rail_journeys)}) for c in result.costs
                        if isinstance(charged[c.id],int) or solver.value(charged[c.id])]
        from .roadbook_timeline import synchronize_daily_guides
        synchronize_daily_guides(result,req)
        for guide in result.daily_guides:
            day_activities = [a for a in result.activities if a.start.date()<=guide.date<=a.end.date()]
            guide.overview = '当天动线为：'+' → '.join(a.title for a in day_activities)+'。具体时段与接驳见下表。'
            dropped = [a.title for a in removed if a.start.date()==guide.date]
            if dropped:
                guide.cutbacks = ['本轮未安排：'+'、'.join(dropped)+'。']
        budget = calculate_budget(result,req)
        # Rebuild the sections that assert route/order/time from the selected data.
        # No second model gets to rewrite the calculated timestamps or amounts.
        daily_routes=['第'+str(index+1)+'天：'+' → '.join(a.title for a in result.activities if a.start.date()<=day<=a.end.date())
                      for index,day in enumerate(req.departure+timedelta(days=i) for i in range((req.returning-req.departure).days+1))]
        amount_text = ('目前未取得可纳入全程合计的金额。' if result.budget_preflight and all(c.unit_cents is None for c in result.costs)
                       else f'已列金额小计 ¥{budget["total_cents"]/100:,.2f}。')
        result.summary=f'本次按{(req.returning-req.departure).days+1}天、{req.people}人、{req.rooms}间房安排。住宿基地：{result.base}。'+'；'.join(daily_routes)+'。'+amount_text
        if budget['overrun_cents']:
            result.summary+=f'比原预算高 ¥{budget["overrun_cents"]/100:,.2f}。'
        if budget['unknown_cost_ids']:
            result.summary+=f'另有{len(budget["unknown_cost_ids"])}项费用未取得金额。'
        transport=[]
        for a in result.activities:
            if a.rail_segment_id in legs:
                leg=legs[a.rail_segment_id]
                transport.append(TransportLeg(label=leg.train_code,route=leg.from_station+' → '+leg.to_station,mode='铁路',
                    timing=f'{a.start:%m-%d %H:%M}—{a.end:%m-%d %H:%M}',fare_note=a.cost_notes or '费用见铁路及预算明细',
                    transfer_note='保留查询车次时刻',evidence_ids=a.evidence_ids))
            elif a.driving_journey_id:
                journey=next((j for j in result.driving_journeys if j.id==a.driving_journey_id),None)
                if journey:
                    transport.append(TransportLeg(label='去程自驾' if journey.direction=='outbound' else '返程自驾',
                        route=journey.origin+' → '+journey.destination,mode='自驾',
                        timing=f'{a.start:%m-%d %H:%M}—{a.end:%m-%d %H:%M}',
                        fare_note=f'地图约 {journey.distance_meters/1000:.1f} 公里；过路费'+('已取得' if journey.tolls_cents is not None else '待核实'),
                        transfer_note='驾驶时长来自地图；另留途中休息，不含临时停留',evidence_ids=a.evidence_ids))
            elif a.transfer_minutes:
                mode_name={'walking':'步行','driving':'自驾' if req.transport_mode=='driving' else '驾车/出租车','transit':'公共交通'}[a.travel_mode]
                transport.append(TransportLeg(label=a.title,route=(a.origin_location or '前项地点')+' → '+(a.destination_location or a.location or '本项地点'),
                    mode=mode_name,
                    timing=f'接驳约{a.transfer_minutes}分钟，另留{a.buffer_minutes}分钟缓冲；本项{a.start:%m-%d %H:%M}开始',
                    fare_note=a.cost_notes or '费用见市内交通明细',transfer_note='接驳包含在本项时间块内' if a.includes_transfer else '接驳在本项开始前完成',
                    evidence_ids=a.evidence_ids))
        result.transport_legs=transport
        result.computation = dict(engine=ENGINE,status=name,attempts=attempts,
            budget=budget,budget_needs_alternatives=budget_cap is None or not budget['complete'],
            selected_activity_ids=sorted(selected),deferred_activity_ids=[a.id for a in removed],
            routes=used_routes,missing_routes=missing,
            preference_gap=solver.value(sum(preference_gaps)),
            issues=[],policy={'time_unit':'minute','money_unit':'cent','daytime':'07:00—22:00，固定交通与必要接驳可在此前后',
                'unprovided_visit_duration':'采用候选游览时长的60%且不少于30分钟作为下限；可显式提供min_duration_minutes',
                'cross_day_changes':'由Agent明确提出跨日候选后重新求解'},
            schedule=[dict(id=a.id,title=a.title,start=a.start.isoformat(),end=a.end.isoformat()) for a in result.activities])
        result.computation['minimum_visit_minutes'] = {a.id:_service_duration(a)[0] for a in ordered}
        result.computation['before_schedule'] = [dict(id=a.id,start=a.start.isoformat(),end=a.end.isoformat()) for a in original.activities]
        result.computation['benefits'] = dict(
            overlaps_before=sum(a.end>b.start for a,b in zip(ordered,ordered[1:])),
            overlaps_after=sum(a.end>b.start for a,b in zip(result.activities,result.activities[1:])),
            known_savings_cents=calculate_budget(original,req)['total_cents']-budget['total_cents'],
            quantity_corrections=[dict(id=c.id,before=c.quantity,after=cost_quantity(c.basis,req,result.rail_journeys)) for c in original.costs if c.quantity!=cost_quantity(c.basis,req,result.rail_journeys)])
        result.computation['digest'] = schedule_digest(result)
        return result


def computation_issues(plan):
    calculation = plan.computation
    if calculation.get('engine') != ENGINE:
        return []
    issues = [{**item,'status':'fail'} for item in calculation.get('issues',[])]
    if calculation.get('status') in ('FEASIBLE','OPTIMAL') and calculation.get('digest') != schedule_digest(plan):
        issues.append(dict(code='SCHEDULE_RESULT_CHANGED',status='fail',detail='求解后活动、路线或费用发生变化，需要重新计算'))
    if calculation.get('status') not in ('FEASIBLE','OPTIMAL'):
        return issues
    from .timing import required_before
    ordered=sorted(plan.activities,key=lambda a:a.start)
    boarding = boarding_links(plan)
    for index,a in enumerate(ordered):
        if a.id in boarding:
            following = ordered[index+1].id if index+1<len(ordered) else None
            if following != boarding[a.id] and boarding.get(following) != boarding[a.id]:
                issues.append(dict(code='SCHEDULE_CONSTRAINT_BROKEN',status='fail',activity_id=a.id,
                                    detail=f'「{a.title}」后必须衔接对应车次，不能另安排离站活动'))
        if index:
            before=ordered[index-1]
            if (a.start-before.end).total_seconds()/60<required_before(before,a):
                issues.append(dict(code='SCHEDULE_CONSTRAINT_BROKEN',status='fail',activity_id=a.id,detail=f'「{a.title}」前的接驳或缓冲不足，必须重新计算'))
        if a.visit_windows and not any(w.opens<=a.start and a.end<=w.closes for w in a.visit_windows):
            issues.append(dict(code='SCHEDULE_CONSTRAINT_BROKEN',status='fail',activity_id=a.id,detail=f'「{a.title}」未落在来源提供的开放时段内'))
        duration=(a.end-a.start).total_seconds()/60
        service=duration-((a.transfer_minutes or 0)+a.buffer_minutes if a.includes_transfer and not temporal_anchor(a) else 0)
        minimum=calculation.get('minimum_visit_minutes',{}).get(a.id,0)
        if service<minimum:
            issues.append(dict(code='SCHEDULE_CONSTRAINT_BROKEN',status='fail',activity_id=a.id,detail=f'「{a.title}」现场停留不足 {minimum} 分钟'))
    return issues
