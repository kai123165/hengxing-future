from datetime import timedelta
from types import SimpleNamespace
import pytest
from backend.app.contracts import Requirements
from backend.app.railway import query_round_trip, normalize, stations
from backend.app.local_routes import align_rail_transfers
from backend.app.validator import validate
from backend.tests.test_core import REQ
from backend.tests.fixtures import fixture_plan
from backend.tests.test_railway import train,result


@pytest.mark.asyncio
async def test_direct_found_after_many_unusable_candidates_prevents_interline():
    req=Requirements(**{**REQ,'destination':'北京'})
    calls=[]
    async def call(c):
        calls.append(c);a=c['arguments']
        if c['name']=='get-stations-code-in-city':
            city=a['city'];return result([{'station_name':city+s} for s in ('','北','南','西','东')])
        assert c['name']!='get-interline-tickets','Usable direct services should prevent transfer lookup'
        if {a['fromStation'],a['toStation']}=={'保定东','北京西'}:
            return result([train('G123','09:00','11:00',origin=a['fromStation'],dest=a['toStation'],day=a['date'])])
        return result([train('G222','01:00','03:00',origin=a['fromStation'],dest=a['toStation'],day=a['date'],stock='无') for _ in range(6)])
    catalog=[{'name':n,'service':'railway-12306'} for n in ('get-stations-code-in-city','get-tickets','get-interline-tickets')]
    ev=await query_round_trip(req,catalog,call)
    chosen=[j for j in ev.values['railway']['journeys'] if j['recommended']]
    assert len(chosen)==2 and all(len(j['segments'])==1 for j in chosen)
    assert len(stations([{'station_name':'北京'+s} for s in ('','东','西','南','北')],'北京'))==5


def test_same_station_waiting_does_not_add_wait_again_after_train():
    req=Requirements(**REQ);p=fixture_plan(req,1,'normal');day=str(req.departure)
    j=normalize([{'ticketList':[train('G660','08:00','10:00',dest='高碑店东',day=day),train('G662','11:40','13:40',origin='高碑店东',day=day)]}],'outbound',day,'ev',day)[0]
    j.recommended=True;p.rail_journeys=[j]
    a=p.activities[0];a.rail_segment_id=j.segments[0].id;a.start=j.segments[0].departure;a.end=j.segments[0].arrival
    waiting=a.model_copy(update={'id':'wait','rail_segment_id':None,'start':a.end,'end':j.segments[1].departure,'title':'高碑店东站内换乘等待','location':'错误的模型地点','transfer_minutes':298})
    b=a.model_copy(update={'id':'second','rail_segment_id':j.segments[1].id,'start':waiting.end,'end':j.segments[1].arrival,'transfer_minutes':100})
    p.activities=[a,waiting,b];align_rail_transfers(p)
    assert waiting.transfer_minutes==0 and waiting.location=='高碑店东'
    assert b.transfer_minutes==0 and b.buffer_minutes==0
    assert a.start==j.segments[0].departure and b.start==j.segments[1].departure


def test_local_transfer_can_fit_inside_ordinary_visit_block():
    req=Requirements(**REQ);p=fixture_plan(req,1,'normal')
    a,b=p.activities[:2];a.title='普通公园游览';b.start=a.end;b.end=b.start+timedelta(hours=2);b.transfer_minutes=25;b.buffer_minutes=0
    assert not any(i['status']=='fail' for i in validate(p,req,[])['issues'])
    b.transfer_minutes=240
    assert any(i['code']=='TRANSFER_BUFFER_SHORT' for i in validate(p,req,[])['issues'])
    from backend.app.conflicts import build_question
    from backend.app.repair import repair_context
    report=validate(p,req,[])
    question=build_question(report,p,req)
    assert '已包含短途接驳' in question['text'] and '缺少 135 分钟' in question['text']
    context=repair_context(report,p,req,[])
    target=next(t for t in context['repair_targets'] if t['code']=='TRANSFER_BUFFER_SHORT')
    assert target['timing']['earliest_start_if_predecessor_unchanged']==(a.end+timedelta(minutes=135)).isoformat()
