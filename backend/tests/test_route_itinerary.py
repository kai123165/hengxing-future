from datetime import timedelta

from backend.app.contracts import RailJourney,RailSegment,PlaceReference
from backend.app.route_itinerary import build_route_itinerary,prepare_stop
from backend.tests.test_simple_report import explicit_plan


def full_plan():
    req,plan=explicit_plan()
    template=plan.activities[0]
    def moment(offset,hour):return template.start.replace(hour=hour,minute=0)+timedelta(days=offset)
    outward=RailSegment(id='out-leg',train_code='G123',from_station='保定东',to_station='青岛北',departure=moment(0,8),arrival=moment(0,10),duration='2:00')
    back=RailSegment(id='back-leg',train_code='G456',from_station='青岛北',to_station='保定东',departure=moment(2,16),arrival=moment(2,18),duration='2:00')
    plan.rail_journeys=[RailJourney(id='out',direction='outbound',segments=[outward],queried_at='2026-12-03T00:00:00Z',evidence_id='rail',recommended=True),
        RailJourney(id='back',direction='return',segments=[back],queried_at='2026-12-03T00:00:00Z',evidence_id='rail',recommended=True)]
    def activity(id,title,location,day,start,end,**kwargs):
        return template.model_copy(update={'id':id,'title':title,'location':location,'city':'青岛市','start':moment(day,start),'end':moment(day,end),
            'rail_segment_id':None,'place_reference':None,**kwargs})
    hotel=PlaceReference(name='青岛海边酒店',city='青岛市',point='120.36,36.06',evidence_ids=[])
    plan.activities=[
        activity('ride-out','去程铁路','保定东站',0,8,10,rail_segment_id='out-leg'),
        activity('hotel-lunch','酒店附近午餐','青岛海边酒店',0,12,13,place_reference=hotel),
        activity('visit','栈桥游览','栈桥',0,14,16),
        activity('dinner','栈桥附近晚餐','栈桥',0,17,18),
        activity('return-hotel','返回酒店休息','青岛海边酒店',0,19,20,place_reference=hotel),
        activity('next-visit','海边漫步','八大关',1,9,11,origin_location='青岛海边酒店',transfer_before_start=True,transfer_minutes=30,buffer_minutes=10),
        activity('ride-back','返程铁路','青岛北站',2,16,18,rail_segment_id='back-leg'),
    ]
    return req,plan


def test_local_map_starts_at_arrival_and_includes_meals_hotel_and_return():
    req,plan=full_plan();original=plan.model_dump(mode='json')
    data=build_route_itinerary(plan,{},[])
    first=data['days'][0]['stops']
    assert [s['id'] for s in first]==['ride-out:arrival','hotel-lunch','visit','dinner','return-hotel']
    assert first[0]['name']=='青岛北站' and first[0]['city']=='青岛'
    assert first[0]['time']=='10:00 到达' and first[0]['event_kind']=='arrival'
    assert first[1]['location_scope']=='area' and first[1]['place_kind']=='hotel'
    assert first[3]['location_scope']=='area' and first[3]['name']=='栈桥'
    assert first[1]['point']==first[4]['point']==[120.36,36.06]
    assert data['days'][1]['stops'][0]['event_kind']=='day_start'
    assert data['days'][1]['stops'][0]['time']=='08:20 出发'
    assert data['days'][2]['stops'][-1]['event_kind']=='departure'
    assert data['days'][2]['stops'][-1]['name']=='青岛北站'
    assert all(s['name']!='保定东站' for d in data['days'] for s in d['stops'])
    assert plan.model_dump(mode='json')==original


def test_overnight_train_has_arrival_on_the_actual_arrival_day_only():
    req,plan=full_plan()
    leg=plan.rail_journeys[0].segments[0]
    leg.departure=leg.departure.replace(hour=23)
    leg.arrival=leg.arrival.replace(hour=6)+timedelta(days=1)
    plan.activities=[a for a in plan.activities if a.id in ('ride-out','next-visit','ride-back')]
    data=build_route_itinerary(plan,{},[])
    assert data['days'][0]['stops']==[]
    assert data['days'][0]['travel_context'][0]['kind']=='rail'
    arrival=data['days'][1]['stops'][0]
    assert arrival['id']=='ride-out:arrival' and arrival['time']=='06:00 到达'
    assert arrival['point'] is None


def test_unspecified_restaurant_does_not_get_a_fabricated_venue():
    stop=prepare_stop({'id':'meal','kind':'lunch','name':'景区附近','title':'附近午餐','point':None})
    assert stop['location_scope']=='area'
    assert stop['locatable'] is False
    assert stop['point'] is None


def test_same_hotel_luggage_is_an_attached_action_and_detours_are_not_lost():
    req,plan=full_plan()
    hotel=plan.activities[1]
    plan.activities.append(hotel.model_copy(update={'id':'luggage','title':'酒店寄存行李','start':hotel.end,'end':hotel.end+timedelta(minutes=10)}))
    data=build_route_itinerary(plan,{},[])
    first=data['days'][0]['stops']
    assert len(first)==5
    assert first[1]['related_actions'][0]['title']=='酒店寄存行李'
    plan.activities[-1]=plan.activities[-1].model_copy(update={'location':'其他行李寄存点','place_reference':None})
    data=build_route_itinerary(plan,{},[])
    assert any(s['id']=='luggage' for s in data['days'][0]['stops'])
