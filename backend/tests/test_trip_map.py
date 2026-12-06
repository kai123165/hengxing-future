from fastapi.testclient import TestClient

from backend.app import main
from backend.app.contracts import PlaceReference
from backend.app.report import build_map_data
from backend.app.report import route_map_snapshot
from backend.app.store import uid
from backend.app.validator import validate
from backend.tests.test_simple_report import explicit_plan,forecast_evidence


def located_plan():
    req,plan=explicit_plan()
    points=['120.36,36.06','120.35,36.07','120.34,36.08','120.33,36.09','120.32,36.10']
    for index,activity in enumerate(plan.activities):
        activity.city='青岛市'
        activity.place_reference=PlaceReference(name=activity.location or activity.title,city='青岛市',point=points[index%len(points)],evidence_ids=[])
    plan.activities[2].place_reference.point='invalid-point'
    return req,plan


def test_map_snapshot_reuses_coordinates_weather_and_activity_order():
    req,plan=located_plan()
    evidence=[forecast_evidence()]
    data=build_map_data(plan,validate(plan,req,evidence),evidence)
    assert data['version']==1
    assert data['title']=='保定 → 青岛'
    assert len(data['days'])==3
    first=data['days'][0]
    assert first['date']==str(req.departure)
    assert [stop['name'] for stop in first['stops']]==['保定东站','栈桥','中山路','海岸公共区域','闽江路']
    assert first['stops'][0]['point']==[120.36,36.06]
    assert first['stops'][0]['kind']=='transit'
    assert first['stops'][1]['time']=='10:30—12:00（参考，含短途接驳）'
    assert first['stops'][2]['kind']=='lunch'
    assert first['stops'][2]['point'] is None
    assert first['weather']['available'] is True
    assert '10～20℃' in first['weather']['summary']
    assert '毛衣或抓绒' in first['weather']['clothing']
    assert data['bounds']=={'min_lon':120.32,'max_lon':120.36,'min_lat':36.06,'max_lat':36.1}
    assert '不是实际道路或导航路线' in data['disclaimer']
    assert data==build_map_data(plan,validate(plan,req,evidence),evidence)


def test_map_snapshot_handles_missing_coordinates_without_inventing_positions():
    req,plan=explicit_plan()
    data=build_map_data(plan,{},[])
    assert data['bounds'] is None
    assert all(stop['point'] is None for day in data['days'] for stop in day['stops'])
    assert all(day['weather']['available'] is False for day in data['days'])
    assert '天气待确认' in data['days'][0]['weather']['summary']
    assert '分层穿衣' in data['days'][0]['weather']['clothing']


def test_legacy_plan_gets_map_snapshot_without_rewriting_existing_reports():
    req,plan=located_plan()
    evidence=forecast_evidence()
    record=dict(id=uid(),run_id='legacy-map-run',session_id='legacy-map-session',plan=plan.model_dump(mode='json'),
        validation=validate(plan,req,[evidence]),markdown='历史完整路书原文',simple_markdown='历史简化路书原文',document_format_version=6)
    main.store.put('plans',record)
    main.store.put('evidence',evidence.model_dump(mode='json')|{'run_id':record['run_id']})
    with TestClient(main.app) as client:
        loaded=client.get(f'/api/plans/{record["id"]}').json()
        assert loaded['markdown']=='历史完整路书原文'
        assert loaded['simple_markdown']=='历史简化路书原文'
        from backend.app.report import DOCUMENT_FORMAT_VERSION
        assert loaded['document_format_version']==DOCUMENT_FORMAT_VERSION
        assert loaded['map_data']['days'][0]['weather']['available'] is True
        assert loaded['map_data']['days'][0]['stops'][0]['point']==[120.36,36.06]
        assert client.get(f'/api/plans/{record["id"]}').json()['map_data']==loaded['map_data']


def test_route_coordinates_recover_only_unambiguous_saved_same_city_places():
    from copy import deepcopy
    data={'destination':'青岛','days':[{'stops':[
        {'name':'栈桥','point':None}, {'name':'天主教堂','point':None},
        {'name':'同名公园','point':None}, {'name':'已有坐标','point':[120.1,36.1]},
    ]}]}
    evidence=[{'id':'real-pois','source_type':'real','values':{'responses':[
        {'arguments':{'city':'青岛市'},'result':{'pois':[
            {'name':'栈桥','location':'120.36,36.06'},
            {'name':'同名公园','location':'120.31,36.01'},
            {'name':'同名公园','location':'120.32,36.02'},
            {'name':'已有坐标','location':'120.39,36.09'},
        ]}},
        {'arguments':{'city':'其他城市'},'result':{'pois':[{'name':'天主教堂','location':'121,37'}]}},
    ]}}]
    original=deepcopy(data)
    stops=route_map_snapshot(data,evidence)['days'][0]['stops']
    assert stops[0]['point']==[120.36,36.06]
    assert stops[0]['coordinate_evidence_ids']==['real-pois']
    assert stops[1]['point'] is None
    assert stops[2]['point'] is None
    assert stops[3]['point']==[120.1,36.1]
    assert data==original
    assert route_map_snapshot(data,[dict(evidence[0],source_type='model')])==dict(data,coordinate_system='gcj02')


def test_route_view_keeps_saved_map_and_reports_unchanged():
    from backend.app.report import DOCUMENT_FORMAT_VERSION
    req,parsed=explicit_plan()
    data=build_map_data(parsed,{},[])
    record=dict(id=uid(),run_id='route-view-run',session_id='route-session',plan=parsed.model_dump(mode='json'),
        map_data=data,markdown='原完整路书',simple_markdown='原简化路书',document_format_version=DOCUMENT_FORMAT_VERSION)
    main.store.put('plans',record)
    main.store.put('evidence',{'id':uid(),'run_id':record['run_id'],'source_type':'real','provider':'amap-official','queried_at':'2026-12-03T00:00:00Z','values':{
        'responses':[{'arguments':{'city':'青岛'},'result':{'pois':[{'name':'栈桥','location':'120.36,36.06'}]}}]}})
    with TestClient(main.app) as client:
        loaded=client.get(f'/api/plans/{record["id"]}?route_view=true').json()
        recovered=next(s for d in loaded['route_map_data']['days'] for s in d['stops'] if s['name']=='栈桥')
        assert recovered['point']==[120.36,36.06]
        assert loaded['map_data']==data
        assert loaded['markdown']==record['markdown']
        assert loaded['simple_markdown']==record['simple_markdown']
        assert 'route_map_data' not in client.get(f'/api/plans/{record["id"]}').json()
        assert main.store.get('plans',record['id'])==record
