import asyncio
from copy import deepcopy
from types import SimpleNamespace

from fastapi.testclient import TestClient

from backend.app.route_map import RouteMapResolver,match_place
from backend.app.store import Store,uid


def configure(store):
    store.put('tools',{'id':'amap-official','enabled':True,'status':'connected',
        'allowed_tools':['maps_text_search','maps_search_detail'],'discovered':[
            {'name':'maps_text_search','inputSchema':{'type':'object','required':['keywords','city','citylimit']}},
            {'name':'maps_search_detail','inputSchema':{'type':'object','required':['id']}},
        ]})


class MapGateway:
    def __init__(self,fail=False):self.calls=[];self.fail=fail
    async def call(self,configs,call,emit,domain):
        self.calls.append(call)
        if self.fail:raise RuntimeError('provider unavailable')
        raw={'pois':[
            {'id':'garden','name':'拙政园','typecode':'110202'},
            {'id':'area','name':'拙政园','typecode':'190700'},
            {'id':'parking','name':'拙政园停车场','typecode':'150900'},
        ]} if call['name']=='maps_text_search' else {'id':'garden','name':'拙政园','cityname':'苏州市','location':'120.629,31.325'}
        return SimpleNamespace(model_dump=lambda **kwargs:raw)


def test_missing_search_coordinates_are_fetched_from_details_and_cached(tmp_path):
    store=Store(tmp_path/'route.sqlite3');configure(store)
    gateway=MapGateway();resolver=RouteMapResolver(store,gateway)
    data={'destination':'苏州','days':[{'stops':[
        {'id':'a','name':'拙政园','kind':'outdoor','point':None},
        {'id':'meal','name':'餐馆待定','kind':'lunch','point':None,'locatable':False},
        {'id':'b','name':'已定位','kind':'indoor','point':[120.6,31.3]},
    ]},{'stops':[{'id':'c','name':'拙政园','kind':'outdoor','point':None}]}]}
    original=deepcopy(data)
    result=asyncio.run(resolver.resolve(data))
    assert (result['located'],result['total'],result['unresolved'])==(3,4,['餐馆待定'])
    assert len(gateway.calls)==2
    assert gateway.calls[1]['arguments']=={'id':'garden'}
    assert result['map_data']['days'][0]['stops'][0]['point']==[120.629,31.325]
    assert result['map_data']['days'][0]['stops'][1]['point'] is None
    assert data==original
    cached=store.list('route_places')
    assert len(cached)==1 and len(cached[0]['responses'])==2
    assert asyncio.run(RouteMapResolver(store,gateway).resolve(data))['located']==3
    assert len(gateway.calls)==2


def test_provider_failure_and_disabled_tools_leave_missing_points_honest(tmp_path):
    store=Store(tmp_path/'route.sqlite3');configure(store)
    gateway=MapGateway(fail=True)
    data={'destination':'苏州','days':[{'stops':[{'id':'a','name':'拙政园','kind':'outdoor','point':None}]}]}
    result=asyncio.run(RouteMapResolver(store,gateway).resolve(data))
    assert result['unresolved']==['拙政园'] and result['located']==0
    assert store.list('route_places')==[]
    tool=store.get('tools','amap-official');tool['enabled']=False;store.put('tools',tool)
    assert asyncio.run(RouteMapResolver(store,gateway).resolve(data))['located']==0
    assert len(gateway.calls)==1


def test_place_matching_rejects_wrong_city_and_ambiguous_locations():
    rows=[{'name':'公园','city':'苏州','point':'120,31'},{'name':'公园','city':'苏州','point':'121,31'}]
    assert match_place(rows,'公园','苏州') is None
    assert match_place(rows[:1],'公园','其他城市') is None
    assert match_place([{'name':'公园停车场','city':'苏州','point':'120,31'}],'公园','苏州') is None
    assert match_place([{'name':'苏州七里山塘景区','city':'苏州','point':'120,31'}],'七里山塘','苏州')


def test_route_resolve_api_preserves_original_roadbook(monkeypatch,tmp_path):
    from backend.app import main
    from backend.app.report import DOCUMENT_FORMAT_VERSION
    monkeypatch.setattr(main,'store',Store(tmp_path/'api-route.sqlite3'))
    configure(main.store)
    gateway=MapGateway()
    monkeypatch.setattr(main,'route_map_resolver',RouteMapResolver(main.store,gateway))
    record={'id':uid(),'run_id':uid(),'document_format_version':DOCUMENT_FORMAT_VERSION,
            'markdown':'原有路书原文','simple_markdown':'原有简化版','map_data':{'destination':'苏州','days':[{'stops':[
                {'id':'a','name':'拙政园','kind':'outdoor','point':None},
            ]}]}}
    main.store.put('plans',record)
    with TestClient(main.app) as client:
        result=client.post('/api/plans/'+record['id']+'/route-map/resolve')
        assert result.status_code==200
        assert result.json()['located']==1
    assert main.store.get('plans',record['id'])==record
