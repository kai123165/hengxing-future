import json
from datetime import timedelta
from types import SimpleNamespace
from fastapi.testclient import TestClient
from backend.app import main,local_routes
from backend.app.contracts import Requirements
from backend.app.supervisor import Supervisor
from backend.app.timing import required_before
from backend.app.conflicts import build_question
from backend.tests.fixtures import fixture_plan
from backend.tests.test_core import REQ,wait
from backend.tests.test_railway import train
from backend.app.railway import normalize


def test_unverified_map_place_and_step_duration_cannot_create_a_verified_leg():
    vague={'city':'广州市','location':'113.337265,22.823411','level':'未知'}
    assert local_routes.geocode_point({'results':[vague]},'广州') is None
    route={'route':{'paths':[{'steps':[{'duration':26},{'duration':70}]}]}}
    assert local_routes.route_minutes(route) is None
    route['route']['paths'][0]['duration']=3900
    assert local_routes.route_minutes(route)==65


def test_transport_endpoint_matches_arrival_not_departure_and_transit_has_no_visit_minimum():
    p=fixture_plan(Requirements(**REQ),1,'normal');a,b,c=p.activities[:3]
    a.title='邯郸东站出站并打车前往酒店';a.location='邯郸东站';a.travel_mode='driving'
    b.title='酒店寄存行李并短暂休整';b.location='实际酒店';b.start=a.end
    c.title='酒店打车前往邯郸站';c.location='邯郸站';c.start=b.end;c.end=c.start+timedelta(minutes=20);c.transfer_minutes=10;c.buffer_minutes=0
    local_routes.align_local_transfers(p)
    assert a.location=='实际酒店' and a.includes_transfer
    assert b.location=='实际酒店' and not b.includes_transfer
    assert c.location=='邯郸站' and c.includes_transfer
    assert required_before(b,c)==0


def test_return_to_hotel_for_luggage_is_not_changed_to_next_train_station():
    p=fixture_plan(Requirements(**REQ),1,'normal');a,b=p.activities[:2]
    a.title='打车返回酒店取行李';a.location='实际酒店'
    b.title='酒店打车前往邯郸站';b.location='邯郸站'
    local_routes.align_local_transfers(p)
    assert a.location=='实际酒店'


def test_correcting_taxi_block_keeps_entry_time_before_real_train():
    req=Requirements(**REQ);p=fixture_plan(req,1,'normal');a,b=p.activities[:2]
    j=normalize([train(day=str(req.departure))],'outbound',str(req.departure),'e','stamp')[0]
    p.rail_journeys=[j];b.rail_segment_id=j.segments[0].id;b.start=j.segments[0].departure;b.end=j.segments[0].arrival
    a.start=b.start-timedelta(minutes=20);a.end=b.start;a.title='打车前往车站';a.location=j.segments[0].from_station
    local_routes.align_local_transfers(p);local_routes.align_rail_transfers(p)
    assert a.includes_transfer and b.transfer_minutes==0 and b.buffer_minutes>=20


def test_agent_chooses_verified_driving_alternative_with_fare_pending(monkeypatch):
    models=[];tools=[]
    req_data={**REQ,'budget_cents':300000,'hard_constraints':['火车站已预约固定出发，酒店已预约会议']}
    class Model:
        async def json(self,prompt,data,**kwargs):
            models.append(data)
            if not data['previous']:
                p=fixture_plan(Requirements(**data['requirements']),data['version'],'normal')
                a,b=p.activities[:2];a.title='市区出发';a.location='火车站';a.end=a.start+timedelta(minutes=30)
                a.fixed_time=True
                b.location='酒店';b.title='酒店参加会议';b.start=a.end+timedelta(minutes=30);b.end=b.start+timedelta(minutes=30);b.travel_mode='walking';b.buffer_minutes=0
                b.reservation='已预约';b.fixed_time=True
                return p.model_dump(mode='json')
            target=next(t for t in data['diagnostic']['repair_targets'] if t['code']=='TRANSFER_BUFFER_SHORT')
            options=target['route_alternatives'][0]['options']
            driving=next(o for o in options if o['travel_mode']=='driving')
            assert driving['minutes']==10 and driving['fare_status']=='unknown'
            local=next(c for c in data['previous']['costs'] if c['category']=='local_transport')
            assert local['unit_cents'] is None
            return {'activity_updates':[{'id':target['timing']['activity_id'],'travel_mode':'driving'}],
                'cost_updates':[{'id':local['id'],'unit_cents':2000,'reliability':'estimate'}]}
    names=['maps_geo','maps_direction_walking','maps_direction_driving']
    monkeypatch.setattr(local_routes,'tool_catalog',lambda *args:[{'name':n,'service':'amap-official'} for n in names])
    monkeypatch.setattr(local_routes,'validate_calls',lambda *args:None)
    async def call(configs,tool,emit,node):
        tools.append(tool['name'])
        if tool['name']=='maps_geo':v={'results':[{'location':'114.5,36.6' if tool['arguments']['address']=='火车站' else '114.6,36.7','level':'兴趣点'}]}
        else:v={'route':{'duration':str(107*60 if tool['name']=='maps_direction_walking' else 600)}}
        return SimpleNamespace(structuredContent=v,model_dump=lambda **kwargs:{'structuredContent':v})
    monkeypatch.setattr(main.coordinator.scheduler.engine.gateway,'call',call)
    monkeypatch.setattr(main.coordinator.supervisor,'plan',Supervisor(Model()).plan)
    with TestClient(main.app) as c:
        sid=c.post('/api/sessions').json()['id']
        run=c.post(f'/api/sessions/{sid}/runs',json={'requirements':req_data,'request_id':'change-method'}).json()
        run=wait(c,run['id'])
        assert run['status']=='completed' and len(models)==1
        assert any(event['event_type']=='schedule.solved' for event in run['events'])
        assert tools.count('maps_direction_driving')==2  # Both directions are distinct matrix entries.
        assert not any(m.get('kind')=='negotiation' for m in c.get(f'/api/sessions/{sid}').json()['messages'])
        latest=max(run['plans'],key=lambda p:p['plan']['version'])
        assert latest['plan']['activities'][1]['travel_mode']=='driving'
        local=next(c for c in latest['plan']['costs'] if c['category']=='local_transport')
        assert local['unit_cents'] is None and local['label'] in latest['validation']['budget_sources']['unknown']
        assert latest['plan']['requirements']==run['requirements']


def test_pure_schedule_failure_does_not_request_changed_dates_or_budget():
    req=Requirements(**REQ);p=fixture_plan(req,1,'normal')
    report={'status':'fail','total_cents':200000,'issues':[{'code':'TRANSFER_BUFFER_SHORT','status':'fail','detail':p.activities[1].id+' 间隔不足'}]}
    q=build_question(report,p,req)
    assert '放宽条件' in q['text'] and '行程天数' not in q['text']
    assert not any(a['id'] in ('edit_requirements','adjust_budget') for a in q['actions'])
