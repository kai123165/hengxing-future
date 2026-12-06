from datetime import datetime, timedelta

import pytest

from backend.app.contracts import Activity, Plan, Requirements
from backend.app.itinerary_policy import content_quality, content_targets, rail_pair_quality, early_return_requested
from backend.app.journey_time import skeleton
from backend.app.railway import normalize, query_round_trip
from backend.app.validator import validate
from backend.tests.test_railway import train, result, STAMP


def trip():
    req=Requirements(origin='保定',destination='北京',departure='2026-12-01',returning='2026-12-02',
                     people=1,rooms=1,budget_cents=300000,preferences=['轻松'])
    out=normalize([train('G11','09:00','11:00','保定东','北京',str(req.departure))],'outbound',str(req.departure),'rail',STAMP)[0]
    back=normalize([train('G12','18:00','20:00','北京','保定东',str(req.returning))],'return',str(req.returning),'rail',STAMP)[0]
    out.recommended=back.recommended=True
    plan=Plan(version=1,requirement_version=1,requirements=req,summary='北京两天轻松游',base='酒店',
              activities=[],costs=[],transport=[],lodging_food=[],weather_strategy='',unknowns=[],checklist=[],rail_journeys=[out,back])
    return req,plan


def activity(day,id,title,start,end,location=None,transfer=0):
    return Activity(id=id,title=title,reason='就近游览',location=location or title,city='北京',
                    start=datetime.fromisoformat(f'{day}T{start}:00+08:00'),end=datetime.fromisoformat(f'{day}T{end}:00+08:00'),
                    transfer_minutes=transfer,travel_mode='transit')


def complete():
    req,plan=trip()
    for index,day in enumerate([str(req.departure),str(req.returning)]):
        plan.activities.extend([
            activity(day,f'{index}-a','游览天坛公园','11:00' if index==0 else '09:00','12:30' if index==0 else '10:30'),
            activity(day,f'{index}-lunch','午餐就近用餐','12:30','13:15','天坛公园'),
            activity(day,f'{index}-b','参观故宫','14:00','16:00'),
        ])
    plan.activities.append(activity(str(req.departure),'dinner','晚餐就近用餐','18:00','19:00','故宫'))
    return req,plan


def test_relaxed_two_day_trip_has_two_core_visits_per_usable_day():
    req,plan=complete()
    quality=content_quality(plan,req)
    assert [d['minimum_visits'] for d in quality['days']]==[2,2]
    assert [d['visit_count'] for d in quality['days']]==[2,2]
    assert quality['issues']==[]


def test_required_meals_survive_optional_activity_selection():
    from backend.app.journey_time import meal_kind
    from backend.app.planning_solver import solve_itinerary,TravelArc
    req,plan=complete()
    from backend.app.journey_time import normalize as normalize_plan
    plan=normalize_plan(plan,req)
    arcs=[TravelArc(a.id,b.id,0,'estimate',(),b.travel_mode,a.location,b.location)
          for a in plan.activities for b in plan.activities if a.id!=b.id]
    result=solve_itinerary(plan,req,arcs)
    assert result.computation['status'] in ('OPTIMAL','FEASIBLE')
    for target in content_targets(req,result.time_skeleton):
        meals={meal_kind(a) for a in result.activities if str(a.start.date())==target['date']}
        assert set(target['meals'])<=meals


def test_meal_alternative_uses_existing_location_without_inventing_restaurant_or_price():
    from backend.app.itinerary_policy import add_meal_candidates
    from backend.app.journey_time import normalize as normalize_plan,meal_kind
    req,plan=complete()
    plan.activities=[a for a in plan.activities if not meal_kind(a)]
    plan=normalize_plan(plan,req)
    costs=plan.model_dump(mode='json')['costs']
    locations={a.location for a in plan.activities}
    add_meal_candidates(plan,req)
    count=len(plan.activities)
    add_meal_candidates(plan,req)
    assert len(plan.activities)==count
    meals=[a for a in plan.activities if meal_kind(a)]
    assert meals and all(a.location in locations and '餐馆待确认' in a.title for a in meals)
    assert plan.model_dump(mode='json')['costs']==costs


def test_night_visit_has_evening_windows_instead_of_morning():
    from backend.app.journey_time import bounds
    req,plan=trip()
    night=activity(str(req.departure),'night','夜游景区','19:00','20:00')
    windows=bounds(night,req,plan.rail_journeys)
    assert windows and all(start.hour>=18 for start,end in windows)


def test_station_transfer_cannot_leave_station_for_another_visit_before_its_train():
    from backend.app.journey_time import normalize as normalize_plan
    from backend.app.planning_solver import solve_itinerary,TravelArc
    req,plan=complete()
    transfer=activity(str(req.returning),'station-transfer','前往北京站','04:00','05:00','北京站')
    transfer.includes_transfer=True
    plan.activities.append(transfer)
    plan=normalize_plan(plan,req)
    arcs=[TravelArc(a.id,b.id,0,'estimate',(),b.travel_mode,a.location,b.location)
          for a in plan.activities for b in plan.activities if a.id!=b.id]
    solved=solve_itinerary(plan,req,arcs)
    assert solved.computation['status'] in ('OPTIMAL','FEASIBLE')
    ordered=sorted(solved.activities,key=lambda a:a.start)
    index=next(n for n,a in enumerate(ordered) if a.id==transfer.id)
    return_leg=solved.rail_journeys[1].segments[0]
    assert ordered[index+1].rail_segment_id==return_leg.id
    assert ordered[index].start.hour>=14


def test_arrival_station_transfer_follows_outbound_train_on_arrival_day():
    from backend.app.journey_time import normalize as normalize_plan
    from backend.app.planning_solver import solve_itinerary,TravelArc
    req,plan=complete()
    transfer=activity(str(req.departure),'arrival-transfer','抵达北京站，接驳至酒店','11:00','12:00','酒店')
    transfer.includes_transfer=True
    plan.activities.append(transfer)
    plan=normalize_plan(plan,req)
    arcs=[TravelArc(a.id,b.id,0,'estimate',(),b.travel_mode,a.location,b.location)
          for a in plan.activities for b in plan.activities if a.id!=b.id]
    solved=solve_itinerary(plan,req,arcs)
    assert solved.computation['status'] in ('OPTIMAL','FEASIBLE')
    ordered=sorted(solved.activities,key=lambda a:a.start)
    index=next(n for n,a in enumerate(ordered) if a.id==transfer.id)
    assert ordered[index].start.date()==req.departure
    assert ordered[index-1].rail_segment_id==plan.rail_journeys[0].segments[-1].id


def test_default_meal_is_a_preference_but_explicit_user_meal_is_required():
    req,plan=complete()
    plan.activities=[a for a in plan.activities if '午餐' not in a.title]
    issues=content_quality(plan,req)['issues']
    assert any(i['code']=='SCHEDULE_MEAL_MISSING' and i['status']=='warn' for i in issues)
    req.hard_constraints=['每天必须安排午餐']
    assert any(i['code']=='SCHEDULE_MEAL_MISSING' and i['status']=='fail' for i in content_quality(plan,req)['issues'])


def test_one_short_attraction_cannot_pass_as_two_complete_days():
    req,plan=trip()
    plan.activities=[activity(str(req.departure),'temple','游览天坛','16:00','17:00',transfer=30)]
    report=validate(plan,req,[])
    sparse=[i for i in report['issues'] if i['code']=='SCHEDULE_CONTENT_SPARSE']
    assert len(sparse)==2
    assert [i['status'] for i in sparse]==['warn','fail']
    assert any(i['code']=='SCHEDULE_VISIT_TOO_SHORT' for i in report['issues'])
    assert any(i['code']=='SCHEDULE_MEAL_MISSING' for i in report['issues'])


def test_rest_and_duplicate_venue_cannot_pad_attraction_count():
    req,plan=complete()
    plan.activities[2].location=plan.activities[0].location
    plan.activities.append(activity(str(req.departure),'hotel','回酒店休息','20:00','22:00','实际酒店'))
    quality=content_quality(plan,req)
    assert quality['days'][0]['visit_count']==1
    assert any(i['code']=='SCHEDULE_CONTENT_SPARSE' for i in quality['issues'])


def test_missing_dinner_is_not_hidden_by_the_daily_food_budget():
    req,plan=complete()
    plan.activities=[a for a in plan.activities if a.id!='dinner']
    assert any(i['code']=='SCHEDULE_MEAL_MISSING' and '晚餐' in i['detail'] for i in content_quality(plan,req)['issues'])


def test_long_walking_transfer_requires_a_better_route_unless_user_asked_to_hike():
    req,plan=complete()
    plan.activities[0].travel_mode='walking';plan.activities[0].transfer_minutes=128
    walk=[i for i in content_quality(plan,req)['issues'] if i['code']=='SCHEDULE_LONG_WALK']
    assert walk and walk[0]['status']=='warn'
    req.preferences=['全程徒步']
    assert not any(i['code']=='SCHEDULE_LONG_WALK' for i in content_quality(plan,req)['issues'])


def test_student_fun_preferences_raise_the_daily_visit_target():
    req,_=trip();req.preferences=['两个大学生同行，希望多安排好看好玩的景点']
    targets=content_targets(req,{'windows':[{'start':'2026-12-04T09:00:00+08:00','end':'2026-12-04T21:00:00+08:00'}]})
    assert targets[0]['pace']=='rich'
    assert targets[0]['minimum_visits']==3


def test_relaxed_trip_does_not_treat_a_305_minute_day_as_two_required_visits():
    req,_=trip();req.preferences=['轻松游']
    targets=content_targets(req,{'windows':[{'start':'2026-12-04T09:00:00+08:00','end':'2026-12-04T15:05:00+08:00'}]})
    assert targets[0]['usable_minutes']==305
    assert targets[0]['minimum_visits']==1
    assert targets[0]['pace']=='relaxed'


def test_real_short_travel_days_and_explicit_rest_do_not_force_two_sights():
    req,plan=trip()
    out,back=plan.rail_journeys
    out.segments[0].departure=out.segments[0].departure.replace(hour=17)
    out.segments[0].arrival=out.segments[0].arrival.replace(hour=19)
    back.segments[0].departure=back.segments[0].departure.replace(hour=7)
    back.segments[0].arrival=back.segments[0].arrival.replace(hour=9)
    quality=content_quality(plan,req)
    assert not any(i['status']=='fail' for i in quality['issues'])
    assert any(i['code']=='SCHEDULE_EARLY_RETURN' for i in quality['issues'])
    req,plan=trip();req.preferences=['以休息为主']
    assert all(t['minimum_visits']==0 for t in content_targets(req,skeleton(req,plan.rail_journeys)))


@pytest.mark.asyncio
@pytest.mark.parametrize('economy',[False,True])
async def test_small_fare_saving_cannot_erase_day_two(economy):
    req,_=trip()
    async def call(query):
        args=query['arguments'];day=args['date'];out=day==str(req.departure)
        times=[('G7814','14:18','15:22',73),('G7818','10:19','11:28',81)] if out else [('G3837','06:50','07:54',61),('G7817','15:25','16:31',69)]
        rows=[]
        for code,start,end,fare in times:
            row=train(code,start,end,args['fromStation'],args['toStation'],day)
            duration=datetime.fromisoformat(day+'T'+end)-datetime.fromisoformat(day+'T'+start)
            row['lishi']=f'{duration.seconds//3600:02}:{duration.seconds//60%60:02}'
            row['prices'][0]['price']=fare;rows.append(row)
        return result(rows)
    ev=await query_round_trip(req,[{'service':'railway-12306','name':'get-tickets'}],call,economy=economy)
    selected=[j for j in ev.values['railway']['journeys'] if j['recommended']]
    assert [j['segments'][0]['train_code'] for j in selected]==['G7818','G7817']
    assert ev.values['railway']['budget_search']['selected_cents']==15000
    assert all(m>=300 for m in ev.values['railway']['budget_search']['daytime_visit_minutes'])


def test_explicit_morning_return_does_not_receive_default_afternoon_penalty():
    req,plan=trip()
    plan.rail_journeys[1].segments[0].departure=plan.rail_journeys[1].segments[0].departure.replace(hour=7)
    pair=tuple(plan.rail_journeys)
    assert rail_pair_quality(pair,req)[0]>0
    req.hard_constraints=['第二天早上返程']
    assert rail_pair_quality(pair,req)[0]==0


def test_rejecting_morning_return_keeps_the_default_afternoon_preference():
    req,_=trip();req.hard_constraints=['不要第二天早上返程']
    assert not early_return_requested(req)


def test_content_failure_selects_a_repair_strategy_that_adds_visits_and_meals():
    from backend.app.loop import strategy
    from backend.app.repair import repair_context
    req,plan=trip()
    report=validate(plan,req,[])
    family,instruction=strategy(report,[])
    assert family=='content' and '补齐' in instruction
    context=repair_context(report,plan,req,[])
    assert any(t['code']=='SCHEDULE_CONTENT_SPARSE' for t in context['repair_targets'])
    assert context['itinerary_quality']['days'][1]['minimum_visits']==2


def test_early_return_limitation_is_visible_in_both_roadbook_versions():
    from backend.app.report import render,render_simple
    req,plan=complete()
    plan.rail_journeys[1].segments[0].departure=plan.rail_journeys[1].segments[0].departure.replace(hour=7)
    report={'total_cents':0,'remaining_cents':req.budget_cents,'issues':[]}
    for text in [render(plan,report,[]),render_simple(plan,report,[])]:
        assert '实际游玩时间提醒' in text and '第二天主要用于返程' in text
