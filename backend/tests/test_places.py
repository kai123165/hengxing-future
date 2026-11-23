import json
import pytest
from backend.app.contracts import Requirements, Evidence, PlaceReference
from backend.app.places import candidates,resolve_places
from backend.app.local_routes import RouteQueries
from backend.tests.fixtures import fixture_plan
from backend.tests.test_core import REQ


def source():
    return Evidence(id='places',source_type='real',provider='amap-official',queried_at='2026-11-18T00:00:00+08:00',
        values={'responses':[{'arguments':{'city':'青岛'},'result':{'content':[{'type':'text','text':json.dumps({'pois':[
            {'name':'具名酒店(车站店)','cityname':'青岛市','location':'120.1,36.1','type':'住宿服务'},
            {'name':'实际博物馆','cityname':'青岛市','location':'120.2,36.2','type':'风景名胜'}]})}]}}]})


def test_named_hotel_is_shared_by_checkout_and_generic_meal_stays_nearby():
    req=Requirements(**REQ);p=fixture_plan(req,1,'normal');a,b,c=p.activities[:3]
    a.title='办理酒店入住';a.location='车站附近住宿（建议具名酒店(车站店)或同类）'
    b.title='酒店附近午餐';b.location='酒店附近餐馆'
    c.title='酒店退房取行李';c.location='车站附近酒店'
    old_prices=[item.unit_cents for item in p.costs]
    concat=[source()]
    q=resolve_places(p,concat)
    assert [x.location for x in q.activities[:3]]==['具名酒店(车站店)']*3
    assert q.activities[0].place_reference.point=='120.1,36.1'
    assert '餐馆尚未指定' in q.activities[1].practical_tips[-1]
    assert [item.unit_cents for item in q.costs]==old_prices
    assert not p.activities[0].place_reference


def test_forged_reference_and_other_city_are_not_used():
    req=Requirements(**REQ);p=fixture_plan(req,1,'normal');a=p.activities[0]
    a.location='实际博物馆';a.city='北京'
    a.place_reference=PlaceReference(name=a.location,city='北京',point='1,2',evidence_ids=['invented'])
    q=resolve_places(p,[source()])
    assert q.activities[0].place_reference is None


@pytest.mark.asyncio
async def test_verified_poi_coordinates_do_not_need_another_geocode_request():
    req=Requirements(**REQ);p=fixture_plan(req,1,'normal');p.activities[0].location='实际博物馆'
    p=resolve_places(p,[source()])
    client=RouteQueries(p,[],None,lambda *a,**k:None,{})
    assert await client.point('青岛','实际博物馆')=='120.2,36.2'
    assert len(candidates([source()]))==2
