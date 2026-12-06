import pytest
from fastapi.testclient import TestClient
from backend.app import main
from backend.app.knowledge import retrieve,city_introduction

@pytest.fixture(autouse=True)
def separate_knowledge(monkeypatch,tmp_path):
    monkeypatch.setenv('TRAVEL_DATA_DIR',str(tmp_path))

def test_seed_list_search_and_retrieval():
    with TestClient(main.app) as c:
        data=c.get('/api/knowledge').json()
        assert data['total']>=390 and len(data['provinces'])==34
        result=c.get('/api/knowledge',params={'q':'青岛','province':'山东省'}).json()
        assert result['records'][0]['city']=='青岛'
        assert c.get('/api/knowledge/retrieve',params={'q':'鼓浪屿'}).json()['records'][0]['city']=='厦门'

def test_edit_affects_actual_city_introduction_and_index_revision():
    with TestClient(main.app) as c:
        before=retrieve('青岛')[0]
        body={k:before[k] for k in ('province','city','intro','aliases')}
        body['intro']='修改后的青岛城市介绍。\n保留段落与自定义内容。'
        response=c.put('/api/knowledge/records/'+before['id'],json=body)
        assert response.status_code==200,response.text
        after=retrieve('青岛')[0]
        assert after['intro']==body['intro'] and after['source_revision']!=before['source_revision']
        assert after['custom'] and after['source_file'].endswith('.sqlite3')
        assert body['intro'] in city_introduction('青岛')['text']

def test_add_alias_delete_and_restore_builtin():
    with TestClient(main.app) as c:
        body={'province':'测试地区','city':'测试新城','intro':'仅用于回归验证。','aliases':['测试别名']}
        added=c.post('/api/knowledge/records',json=body)
        assert added.status_code==200 and retrieve('测试别名')[0]['city']=='测试新城'
        assert c.post('/api/knowledge/records',json=body).status_code==409
        assert c.delete('/api/knowledge/records/'+added.json()['id']).status_code==200
        assert not retrieve('测试别名')
        original=retrieve('青岛')[0];restore={k:original[k] for k in ('province','city','intro','aliases')}
        assert c.delete('/api/knowledge/records/'+original['id']).status_code==200
        assert not retrieve('青岛')
        assert c.post('/api/knowledge/records',json=restore).status_code==200
        assert retrieve('青岛')

def test_invalid_input_does_not_change_records():
    with TestClient(main.app) as c:
        total=c.get('/api/knowledge').json()['total']
        for city,intro in [('  ','介绍'),('城市','  '),('城市\n另一城','介绍')]:
            assert c.post('/api/knowledge/records',json={'province':'测试','city':city,'intro':intro}).status_code==422
        assert c.put('/api/knowledge/records/错误',json={'province':'山东省','city':'青岛','intro':'介绍'}).status_code==422
        assert c.get('/api/knowledge').json()['total']==total

def test_structured_notes_are_searchable_and_resolve_gap():
    from backend.app.knowledge import knowledge_evidence
    with TestClient(main.app) as c:
        knowledge_evidence('测试缺口城')
        assert any(gap['query'] == '测试缺口城' for gap in c.get('/api/knowledge').json()['gaps'])
        body={'province':'测试地区','city':'测试缺口城','intro':'用于验证知识缺口补全。',
              'aliases':[],'tags':['亲子','雨天备选'],'practical':'博物馆周一闭馆，出发前复核。'}
        assert c.post('/api/knowledge/records',json=body).status_code==200
        found=c.get('/api/knowledge',params={'q':'雨天备选'}).json()['records'][0]
        assert found['tags']==['亲子','雨天备选'] and found['practical'].startswith('博物馆')
        assert not any(gap['query']=='测试缺口城' for gap in c.get('/api/knowledge').json()['gaps'])


def test_settings_never_return_credentials(monkeypatch):
    monkeypatch.setenv('MODEL_API_KEY','private-model-test-value')
    monkeypatch.setenv('QWEATHER_API_KEY','private-weather-test-value')
    monkeypatch.setenv('MODEL_BASE_URL','https://user:private-url-test-value@example.invalid/v1?token=private-query-value')
    with TestClient(main.app) as c:
        response=c.get('/api/settings')
        assert response.status_code==200 and response.json()['provider_host']=='example.invalid'
        assert 'private-' not in response.text
