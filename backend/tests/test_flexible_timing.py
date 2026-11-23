from datetime import timedelta
import pytest,httpx
from backend.app.contracts import Requirements
from backend.app.validator import validate
from backend.app.report import render
from backend.tests.fixtures import fixture_plan
from backend.tests.test_core import REQ


def sample(shortfall=15):
    req=Requirements(**REQ);p=fixture_plan(req,1,'normal')
    p.activities[0].title='普通公园游览'
    p.activities[1].start=p.activities[0].end+timedelta(minutes=50-shortfall)
    return req,p


def test_small_ordinary_gap_is_advisory_and_report_keeps_actual_times():
    req,p=sample();start=p.activities[1].start
    r=validate(p,req,[])
    assert r['status']=='unknown'
    assert not any(i['status']=='fail' for i in r['issues'])
    assert p.activities[1].start==start
    assert '参考，含短途接驳' in render(p,r,[])


@pytest.mark.parametrize('shortfall',[100,150])
def test_obvious_gap_remains_blocking(shortfall):
    req,p=sample(shortfall)
    assert any(i['code'] in ('TRANSFER_BUFFER_SHORT','TIME_OVERLAP') and i['status']=='fail' for i in validate(p,req,[])['issues'])


@pytest.mark.parametrize('kind',['train','station','booking'])
def test_fixed_time_is_not_relaxed_even_by_five_minutes(kind):
    req,p=sample(5);a=p.activities[1]
    if kind=='train':a.rail_segment_id='fixed-leg'
    elif kind=='station':a.title='前往车站安检候车'
    else:a.fixed_time=True;a.reservation='已预约'
    assert any(i['code']=='TRANSFER_BUFFER_SHORT' for i in validate(p,req,[])['issues'])


def test_small_overlap_is_advisory_only_without_extra_transfer():
    req,p=sample();a=p.activities[1];a.start=p.activities[0].end-timedelta(minutes=5);a.transfer_minutes=0;a.buffer_minutes=0
    assert not any(i['status']=='fail' for i in validate(p,req,[])['issues'])
    a.start=p.activities[0].end-timedelta(minutes=45)
    assert any(i['code']=='TIME_OVERLAP' for i in validate(p,req,[])['issues'])


def test_ordinary_adjacent_time_blocks_include_local_transfer():
    req,p=sample(20)
    p.activities[2].start=p.activities[1].end+timedelta(minutes=30)
    issues=validate(p,req,[])['issues']
    assert not any(i['status']=='fail' for i in issues)


def test_upstream_flexibility_cannot_consume_station_transfer_time():
    req,p=sample(20)
    p.activities[2].fixed_time=True
    p.activities[2].start=p.activities[1].end+timedelta(minutes=40)
    assert any(i['code']=='TRANSFER_BUFFER_SHORT' for i in validate(p,req,[])['issues'])


def test_single_direction_cost_does_not_multiply_round_trip_again():
    req=Requirements(**REQ);p=fixture_plan(req,1,'normal');c=p.costs[0]
    c.basis='person';c.quantity=req.people;c.label='去程铁路';c.category='rail'
    returning=c.model_copy(update={'id':'return','label':'返程铁路'})
    p.costs.append(returning)
    r=validate(p,req,[])
    assert not any(i['code']=='COST_QUANTITY' for i in r['issues'])
    assert r['total_cents']==200000
    assert '人数 × 单程或单次' in render(p,r,[])


@pytest.mark.asyncio
async def test_model_timeout_has_specific_error_without_repeating_request(monkeypatch):
    from backend.app.adapters import CloudModel
    from backend.app.errors import ExecutionError,describe
    calls=[];original=httpx.AsyncClient
    async def handler(request):
        calls.append(request)
        raise httpx.ReadTimeout('provider slow',request=request)
    monkeypatch.setattr(httpx,'AsyncClient',lambda **kw:original(transport=httpx.MockTransport(handler),**kw))
    with pytest.raises(ExecutionError) as error:await CloudModel().json('test',{})
    assert len(calls)==1 and error.value.code=='MODEL_TIMEOUT'
    assert '超时' in describe(error.value)['message']
