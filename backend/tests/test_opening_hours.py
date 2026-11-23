import json
from datetime import datetime

from backend.app.contracts import Evidence, Requirements, VisitWindow
from backend.app.opening_hours import attach_windows, _daily_ranges
from backend.tests.fixtures import fixture_plan
from backend.tests.test_core import REQ


def test_daily_hours_keep_split_sessions_and_never_simplify_holidays():
    assert _daily_ranges('周一至周日 09:00-12:00；14:00-17:00')==[(540,720),(840,1020)]
    assert _daily_ranges('周二至周日09:00-17:00；节假日另行通知')==[]
    assert _daily_ranges('09:00-17:00，16:00停止入场')==[]
    assert _daily_ranges('每天22:00-02:00')==[(1320,1560)]


def test_windows_are_taken_from_exact_poi_evidence_and_text_json():
    req=Requirements(**REQ);p=fixture_plan(req,1,'normal');p.activities[0].location='测试博物馆'
    ev=Evidence(id='poi',source_type='real',provider='amap-official',queried_at='2026-11-18T00:00:00+08:00',
                values={'result':{'content':[{'type':'text','text':json.dumps({'pois':[{'name':'测试博物馆','business':{'opentime_week':'09:00-17:00'}}]})}]}})
    q=attach_windows(p,[ev])
    assert len(q.activities[0].visit_windows)==3
    assert q.activities[0].visit_windows[0].opens.hour==9
    assert q.activities[0].visit_windows[0].evidence_ids==['poi']
    assert not p.activities[0].visit_windows


def test_model_window_with_an_existing_but_unrelated_source_is_not_trusted():
    req=Requirements(**REQ);p=fixture_plan(req,1,'normal')
    p.activities[0].visit_windows=[VisitWindow(opens=datetime.fromisoformat(f'{req.departure}T10:00:00+08:00'),
        closes=datetime.fromisoformat(f'{req.departure}T11:00:00+08:00'),evidence_ids=['weather'])]
    ev=Evidence(id='weather',source_type='real',provider='weather',queried_at='2026-11-18T00:00:00+08:00')
    assert not attach_windows(p,[ev]).activities[0].visit_windows
