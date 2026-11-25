import json
import re
from datetime import timedelta

from fastapi.testclient import TestClient

from backend.app import main
from backend.app.contracts import Activity, Evidence, Requirements
from backend.app.report import render_simple
from backend.app.store import uid
from backend.app.validator import validate
from backend.tests.fixtures import fixture_plan
from backend.tests.test_core import REQ, wait


def forecast_evidence():
    casts=[]
    for offset,(dayweather,nightweather,high,low) in enumerate([
        ('小雨','多云',20,10),('晴','晴',24,14),('多云','晴',22,12)
    ]):
        day=Requirements(**REQ).departure+timedelta(days=offset)
        casts.append(dict(date=str(day),dayweather=dayweather,nightweather=nightweather,
            daytemp=str(high),nighttemp=str(low),daypower='3',nightpower='3'))
    return Evidence(id='simple-weather',source_type='real',provider='amap-official',
        queried_at=REQ['departure']+'T08:00:00+08:00',values={'responses':[{
            'tool':'maps_weather','result':{'content':[{'type':'text','text':json.dumps(
                {'forecasts':[{'city':'青岛市','casts':casts}]},ensure_ascii=False)}]}}]})


def explicit_plan():
    req=Requirements(**REQ)
    plan=fixture_plan(req,1,'normal')
    template=plan.activities[0]
    rows=[]
    for offset in range(3):
        day=req.departure+timedelta(days=offset)
        items=[('09:00','11:00','老城慢行','老城区'),('12:00','13:00','午餐：海鲜面','中山路'),
            ('14:00','16:00','海岸公共区域散步','海岸公共区域'),('18:00','19:30','晚餐：本地鲁菜','闽江路')]
        if offset==0:
            items.insert(0,('08:00','10:00','G123 保定东→青岛北','保定东站'))
            items[1]=('10:30','12:00','栈桥游览','栈桥')
        if offset==2:
            items[-1]=('16:00','18:00','返程铁路与接驳（班次待核实）','青岛北站')
        for index,(start,end,title,location) in enumerate(items):
            rows.append(Activity.model_validate(template.model_dump()|dict(id=f'simple-{offset}-{index}',
                start=f'{day}T{start}:00+08:00',end=f'{day}T{end}:00+08:00',title=title,location=location)))
    plan.activities=rows
    return req,plan


def test_simple_report_groups_days_meals_weather_and_clothing_without_details():
    req,plan=explicit_plan()
    evidence=[forecast_evidence()]
    text=render_simple(plan,validate(plan,req,evidence),evidence)
    assert '# 保定 → 青岛 · 3天简化版路书' in text
    assert '## 第 1 天' in text and '## 第 3 天' in text
    assert '**天气：** 白天小雨，夜间多云；10～20℃。' in text
    assert '**穿衣：** 毛衣或抓绒、厚外套和长裤；带折叠伞或雨衣。' in text
    assert '**上午：** 栈桥游览' in text
    assert '**午餐：** 海鲜面（中山路）' in text
    assert '**下午：** 海岸公共区域散步' in text
    assert '**晚餐：** 本地鲁菜（闽江路）' in text
    assert 'G123' not in text and '保定东站' not in text and '青岛北站' not in text
    assert not re.search(r'\d{1,2}:\d{2}',text)
    assert not any(word in text for word in ('¥','余票','席别','车次','预约','费用'))


def test_simple_report_uses_clear_fallbacks_for_generic_meals_and_missing_weather():
    req=Requirements(**REQ)
    plan=fixture_plan(req,1,'normal')
    meal=plan.activities[2]
    meal.title='顺路用餐与休息'
    meal.location='青岛市南区'
    text=render_simple(plan,{},[],enforce_quality=False)
    assert '**天气：** 天气待确认' in text
    assert '**穿衣：** 建议分层穿衣，备一件薄外套和雨具。' in text
    assert '**晚餐：** 在青岛市南区就近用餐' in text
    assert '**午餐：** 在当日活动区域就近用餐，餐厅出发前再确认' in text


def test_generated_plan_contains_both_versions_and_simple_markdown_endpoint():
    with TestClient(main.app) as client:
        session=client.post('/api/sessions').json()
        response=client.post(f'/api/sessions/{session["id"]}/runs',json={'requirements':REQ,'request_id':'simple-report'})
        assert response.status_code==200
        run=wait(client,response.json()['id'])
        assert run['status']=='completed',run.get('failure')
        record=next(plan for plan in run['plans'] if plan.get('markdown'))
        assert '简化版路书' in record['simple_markdown']
        assert record['document_format_version']==7
        assert len(record['map_data']['days'])==3
        assert client.get(f'/api/plans/{record["id"]}/simple-markdown').text==record['simple_markdown']
        assert '预算明细' in client.get(f'/api/plans/{record["id"]}/markdown').text


def test_legacy_plan_gets_simple_version_without_rewriting_full_report():
    req=Requirements(**REQ)
    plan=fixture_plan(req,1,'normal')
    record=dict(id=uid(),run_id='legacy-run',session_id='legacy-session',plan=plan.model_dump(mode='json'),
        validation=validate(plan,req,[]),markdown='历史完整路书原文',document_format_version=5)
    main.store.put('plans',record)
    with TestClient(main.app) as client:
        loaded=client.get(f'/api/plans/{record["id"]}').json()
        assert loaded['markdown']=='历史完整路书原文'
        assert '简化版路书' in loaded['simple_markdown']
        assert loaded['document_format_version']==7
        assert len(loaded['map_data']['days'])==3
        assert client.get(f'/api/plans/{record["id"]}/simple-markdown').text==loaded['simple_markdown']
