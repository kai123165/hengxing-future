from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.app import main
from backend.app.contracts import Requirements
from backend.app.destinations import local_destination, resolve_destination
from backend.app.quality import preferences
from backend.app.railway import query_round_trip
from backend.tests.fixtures import fixture_plan
from backend.tests.test_core import REQ, wait
from backend.tests.test_railway import result


def test_chat_keeps_scenic_destination_through_confirmation_and_report(monkeypatch):
    async def route(*args):
        return {'intent':'trip_planning','planning_action':'start','planning_evidence':'我想去九寨沟','requirements':{'destination':'九寨沟'}}

    async def plan(req,evidence,version,previous=None,diagnostic=None):
        assert req.destination=='九寨沟'
        assert req.destination_location.city=='阿坝藏族羌族自治州'
        assert req.weather_area=='九寨沟县'
        p=fixture_plan(req,version,'normal')
        assert any(i.get('subject_id')=='destination:九寨沟景区' for i in preferences(p))
        p.activities[1].location='九寨沟景区'
        return p

    monkeypatch.setattr(main.model,'json',route)
    monkeypatch.setattr(main.coordinator.supervisor,'plan',plan)
    with TestClient(main.app) as client:
        sid=client.post('/api/sessions').json()['id']
        url=f'/api/sessions/{sid}'
        chat=client.post(url+'/messages',json={'text':'我想去九寨沟'}).json()
        message=chat['messages'][-1]
        assert '四川省 · 阿坝藏族羌族自治州 · 九寨沟县' in message['text']
        assert chat['requirements_draft']['destination']=='九寨沟' and chat['run_id'] is None
        selected=client.post(url+'/requirements',json={'values':{**REQ,'destination':'九寨沟'},'expected_message_id':message['id']}).json()
        requirements=selected['requirements'];assert requirements['destination_location']['station']=='黄龙九寨'
        run=client.post(url+'/runs',json={'requirements':requirements,'request_id':'scenic-destination'}).json()
        run=wait(client,run['id'])
        assert run['status']=='completed'
        assert any(event['event_type']=='destination.resolved' for event in run['events'])
        assert '九寨沟景区（四川省 · 阿坝藏族羌族自治州 · 九寨沟县）' in run['plans'][0]['markdown']


@pytest.mark.asyncio
async def test_scenic_rail_queries_use_the_verified_gateway_station():
    query_calls=[]

    async def call(query):
        query_calls.append(query)
        return result([])

    requirements=Requirements(**{**REQ,'destination':'九寨沟'},destination_location=local_destination('九寨沟'))
    catalog=[{'service':'railway-12306','name':name} for name in ('get-stations-code-in-city','get-tickets')]
    evidence=await query_round_trip(requirements,catalog,call)
    trips=[entry['arguments'] for entry in query_calls if entry['name']=='get-tickets']
    assert [(q['fromStation'],q['toStation']) for q in trips]==[('保定','黄龙九寨'),('黄龙九寨','保定')]
    assert any('接驳' in note for note in evidence.values['railway']['notes'])


@pytest.mark.asyncio
async def test_same_name_map_matches_require_qualification():
    regions=[{'id':'1','name':'莲花山公园','pname':'广东省','cityname':'深圳市','adname':'福田区'},
             {'id':'2','name':'莲花山公园','pname':'吉林省','cityname':'长春市','adname':'二道区'}]

    class Gateway:
        async def call(self,configs,call,emit,domain):
            return SimpleNamespace(structuredContent={'pois':regions})

    configs=[{'id':'amap-official','enabled':True,'status':'connected','allowed_tools':['maps_text_search'],
              'discovered':[{'name':'maps_text_search','inputSchema':{'type':'object'}}]}]
    location,question=await resolve_destination('莲花山公园',configs,Gateway())
    assert location is None and '深圳市' in question and '长春市' in question
    location,question=await resolve_destination('广东深圳莲花山公园',configs,Gateway())
    assert question is None and location.district=='福田区' and location.name=='莲花山公园'


@pytest.mark.asyncio
@pytest.mark.parametrize(('query','poi','city','province'),[
    ('西湖','杭州西湖风景名胜区','杭州市','浙江省'),
    ('泰山','泰山风景区','泰安市','山东省'),
])
async def test_landmark_name_resolves_to_its_city(query,poi,city,province):
    class Gateway:
        async def call(self,configs,call,emit,domain):
            if call['name']=='maps_text_search':
                return SimpleNamespace(structuredContent={'pois':[{'id':'poi-1','name':poi,'typecode':'110202'}]})
            return SimpleNamespace(structuredContent={'id':'poi-1','name':poi,'city':city})

    configs=[{'id':'amap-official','enabled':True,'status':'connected',
        'allowed_tools':['maps_text_search','maps_search_detail'],
        'discovered':[{'name':'maps_text_search','inputSchema':{'type':'object'}},
                      {'name':'maps_search_detail','inputSchema':{'type':'object'}}]}]
    location,question=await resolve_destination(query,configs,Gateway())
    assert question is None
    assert location.input_name==query and location.name==poi
    assert location.city==city and location.province==province and location.kind=='spot'


@pytest.mark.asyncio
async def test_scenic_parent_wins_over_same_name_district():
    class Gateway:
        async def call(self,configs,call,emit,domain):
            if call['name']=='maps_text_search':
                return SimpleNamespace(structuredContent={'pois':[
                    {'id':'scenic','name':'杭州西湖风景名胜区','typecode':'110202'},
                    {'id':'district','name':'西湖','typecode':'190205'},
                ]})
            city='杭州市' if call['arguments']['id']=='scenic' else '南昌市'
            return SimpleNamespace(structuredContent={'city':city})

    configs=[{'id':'amap-official','enabled':True,'status':'connected',
        'allowed_tools':['maps_text_search','maps_search_detail'],
        'discovered':[{'name':'maps_text_search','inputSchema':{'type':'object'}},
                      {'name':'maps_search_detail','inputSchema':{'type':'object'}}]}]
    location,question=await resolve_destination('西湖',configs,Gateway())
    assert question is None and location.name=='杭州西湖风景名胜区' and location.city=='杭州市'
