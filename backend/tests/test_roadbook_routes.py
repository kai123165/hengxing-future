import asyncio
from copy import deepcopy

from backend.app.roadbook_routes import RoadbookRouteResolver,read_points,route_geometry
from backend.app.store import Store


def test_walking_steps_keep_road_bends_and_merge_shared_endpoints():
    raw={'route':{'paths':[{'distance':'900','duration':'720','steps':[
        {'polyline':'120.1,31.1;120.12,31.1;120.12,31.12'},
        {'polyline':'120.12,31.12;120.15,31.12'},
    ]}]}}
    route=route_geometry(raw,'walking')
    assert route['parts']==[{'kind':'road','points':[[120.1,31.1],[120.12,31.1],[120.12,31.12],[120.15,31.12]]}]
    assert route['duration_seconds']==720
    assert read_points('nan,31;120,31')==[]
    assert read_points('181,31;120,31')==[]
    assert route_geometry({'route':{'paths':[]}},'walking') is None


def test_transit_preserves_walk_bus_and_ferry_parts_in_order():
    raw={'route':{'transits':[{'segments':[
        {'walking':{'steps':[{'polyline':'118.1,24.4;118.11,24.41'}]},
         'bus':{'buslines':[{'type':'轮渡','polyline':'118.11,24.41;118.13,24.43'}]}},
        {'walking':{'steps':[{'polyline':'118.13,24.43;118.14,24.44'}]}},
    ]}]}}
    route=route_geometry(raw,'transit')
    assert [p['kind'] for p in route['parts']]==['road','ferry','road']


def test_complete_route_includes_meals_and_never_skips_unlocated_stops(tmp_path):
    store=Store(tmp_path/'map.sqlite3')
    store.put('tools',{'id':'amap-official','enabled':True,'status':'connected'})
    resolver=RoadbookRouteResolver(store)
    calls=[]
    async def geometry(origin,destination,mode,city,cityd,config):
        calls.append((origin,destination,mode))
        return {'id':'route-source','parts':[{'kind':'road','points':[origin,destination]}],
                'mode':mode,'duration_seconds':360,'provider':'amap-official'}
    resolver.geometry=geometry
    data={'destination':'苏州','days':[{'stops':[
        {'id':'a','kind':'outdoor','point':[120.1,31.1]},
        {'id':'meal','kind':'lunch','point':[120.11,31.11]},
        {'id':'b','kind':'outdoor','point':[120.12,31.12],'travel_mode':'walking'},
        {'id':'c','kind':'outdoor','point':None},
        {'id':'d','kind':'outdoor','point':[120.14,31.14]},
    ]},{'stops':[{'id':'e','kind':'outdoor','point':[120.15,31.15]}]}]}
    original=deepcopy(data);view=deepcopy(data)
    asyncio.run(resolver.enrich(view))
    assert calls==[([120.1,31.1],[120.11,31.11],'walking'),([120.11,31.11],[120.12,31.12],'walking')]
    assert view['days'][0]['stops'][2]['route_from_previous']['from_id']=='meal'
    assert data==original


def test_geometry_cache_and_permissions_keep_api_key_server_side(tmp_path,monkeypatch):
    import httpx
    store=Store(tmp_path/'routes.sqlite3')
    config={'id':'amap-official','url':'https://mcp.amap.com/mcp','credential_env':'TEST_ROUTE_MAP_KEY',
            'auth_mode':'amap_key','allowed_tools':['maps_direction_walking']}
    monkeypatch.setenv('TEST_ROUTE_MAP_KEY','test-only-map-secret')
    requests=[]
    def handler(request):
        requests.append(request)
        assert request.url.host=='restapi.amap.com'
        assert request.url.params['key']=='test-only-map-secret'
        return httpx.Response(200,json={'status':'1','route':{'paths':[{'steps':[
            {'polyline':'120.1,31.1;120.12,31.1;120.12,31.12'}], 'distance':'500','duration':'360'}]}})
    original=httpx.AsyncClient
    monkeypatch.setattr(httpx,'AsyncClient',lambda **kwargs:original(transport=httpx.MockTransport(handler),**kwargs))
    resolver=RoadbookRouteResolver(store)
    async def run():
        args=([120.1,31.1],[120.12,31.12],'walking','苏州','苏州',config)
        first=await resolver.geometry(*args)
        assert (await resolver.geometry(*args))==first
        assert await resolver.geometry(args[0],args[1],'driving',*args[3:]) is None
    asyncio.run(run())
    assert len(requests)==1
    assert 'test-only-map-secret' not in str(store.list('route_paths'))
