import json
from datetime import timedelta

from fastapi.testclient import TestClient

from backend.app import main
from backend.app.contracts import Activity, Evidence, Requirements
from backend.app.report import DOCUMENT_FORMAT_VERSION, render_simple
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
    assert '10:30—12:00（参考，含短途接驳）** · 栈桥游览' in text
    assert '**午餐：** 海鲜面（中山路）' in text
    assert '14:00—16:00（参考，含短途接驳）** · 海岸公共区域散步' in text
    assert '**晚餐：** 本地鲁菜（闽江路）' in text
    assert 'G123' not in text and '08:00—10:00' not in text
    assert '交通安排待核实' in text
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
    assert '**午餐：**' not in text


def test_station_breakfast_is_a_stop_and_luggage_is_a_note():
    req,plan=explicit_plan()
    first=plan.activities[0]
    first.title='青岛北站附近早餐'
    first.location='青岛北站'
    visit=plan.activities[1]
    visit.transfer_before_start=True
    visit.transfer_minutes=12
    visit.buffer_minutes=3
    luggage=plan.activities[1].model_copy(update={
        'id':'hotel-luggage','title':'先回酒店取行李','location':'青岛花园酒店',
        'start':first.end,'end':visit.start-timedelta(minutes=15),'transfer_minutes':18,
    })
    plan.activities.append(luggage)
    text=render_simple(plan,{},[])
    assert '**早餐：** 青岛北站附近早餐' in text
    assert '栈桥游览' in text and '先回酒店取行李' in text
    assert '青岛北站 → 青岛花园酒店' in text and '预计 18 分钟' in text
    assert '青岛花园酒店 → 栈桥' in text and '预计 12 分钟，计划 10:15 出发' in text
    assert f'{luggage.start:%H:%M}—{luggage.end:%H:%M}' not in text


def test_generated_plan_contains_both_versions_and_simple_markdown_endpoint():
    with TestClient(main.app) as client:
        session=client.post('/api/sessions').json()
        response=client.post(f'/api/sessions/{session["id"]}/runs',json={'requirements':REQ,'request_id':'simple-report'})
        assert response.status_code==200
        run=wait(client,response.json()['id'])
        assert run['status']=='completed',run.get('failure')
        record=next(plan for plan in run['plans'] if plan.get('markdown'))
        assert '简化版路书' in record['simple_markdown']
        assert record['document_format_version']==DOCUMENT_FORMAT_VERSION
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
        assert loaded['document_format_version']==DOCUMENT_FORMAT_VERSION
        assert len(loaded['map_data']['days'])==3
        assert client.get(f'/api/plans/{record["id"]}/simple-markdown').text==loaded['simple_markdown']


def test_saved_source_appendix_is_compacted_without_rewriting_trip_or_evidence():
    req,plan=explicit_plan()
    prefix='# 已保存的路书\n\n住宿价格待确认，预留住宿费用。\n\n'
    suffix='### 未放入本轮日程的可选点位\n\n- 原有备选点\n'
    record=dict(id=uid(),run_id=uid(),session_id='source-presentation',plan=plan.model_dump(mode='json'),
        validation=validate(plan,req,[]),markdown=prefix+'### 查询来源与可靠度\n\n- 旧来源列表\n\n'+suffix,
        document_format_version=9)
    sources=[Evidence(id=uid(),source_type='real',provider='amap-official,amap-official',
        queried_at=f'2026-12-01T07:0{index}:00+00:00',values={'tool':'maps_geo','result':{'kept':'原始响应'}},
        missing=['地图为查询时路线估计，实际出行路况可能变化。']) for index in range(2)]
    for source in sources:main.store.put('evidence',{**source.model_dump(mode='json'),'run_id':record['run_id']})
    main.store.put('plans',record)
    with TestClient(main.app) as client:
        loaded=client.get(f'/api/plans/{record["id"]}').json()
        text=loaded['markdown']
        assert text.startswith(prefix) and text.endswith(suffix)
        assert '| 高德地图 | 2条 | 2026-12-01 15:01（北京时间） |' in text
        assert '<summary>查看完整查询记录（2条）</summary>' in text
        assert '高德地图、高德地图' not in text
        assert text.count('地图为查询时路线估计，实际出行路况可能变化。')==1
        assert all(source.id in text for source in sources)
        assert loaded['plan']==record['plan'] and loaded['validation']==record['validation']
        assert client.get(f'/api/plans/{record["id"]}').json()['markdown']==text
        assert all(main.store.get('evidence',source.id)['values']==source.values for source in sources)
