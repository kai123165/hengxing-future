import json
import pytest
from backend.app.adapters import ToolGateway
from backend.app.contracts import Requirements
from backend.app.railway import query_round_trip, stations
from backend.tests.test_railway import REQ, train, result


CATALOG = [dict(service='railway-12306', name=name, inputSchema={'type': 'object'})
           for name in ('get-stations-code-in-city', 'get-tickets', 'get-interline-tickets')]


def test_city_station_inventory_keeps_fengtai_and_chaoyang():
    rows = [{'station_name': name} for name in ('北京', '北京西', '北京丰台', '北京朝阳', '涿州东')]
    assert stations(rows, '北京') == ['北京', '北京西', '北京丰台', '北京朝阳']


@pytest.mark.asyncio
async def test_direct_beyond_old_station_pair_limit_prevents_transfer_in_both_directions():
    calls = []
    async def call(selection):
        calls.append(selection)
        args = selection['arguments']
        if selection['name'] == 'get-stations-code-in-city':
            suffixes = ('', '北', '南', '西', '东', '朝阳', '丰台') if args['city'] == '北京' else ('', '北', '南', '西', '东')
            return result([{'station_name': args['city'] + suffix} for suffix in suffixes])
        assert selection['name'] != 'get-interline-tickets'
        if {args['fromStation'], args['toStation']} == {'保定东', '北京丰台'}:
            return result([train(origin=args['fromStation'], dest=args['toStation'], day=args['date'])])
        return result([])
    evidence = await query_round_trip(Requirements(**{**REQ, 'destination': '北京'}), CATALOG, call)
    selected = [j for j in evidence.values['railway']['journeys'] if j['recommended']]
    assert len(selected) == 2
    assert all(len(j['segments']) == 1 for j in selected)
    assert {j['direction'] for j in selected} == {'outbound', 'return'}
    assert sum(c['name'] == 'get-tickets' for c in calls) > 50


@pytest.mark.asyncio
@pytest.mark.parametrize('departure,arrival', [('01:00', '03:00'), ('18:00', '20:00')])
async def test_available_direct_is_not_hidden_by_default_time_or_result_limit(departure, arrival):
    async def call(selection):
        args = selection['arguments']
        if selection['name'] == 'get-stations-code-in-city':
            return result([])
        assert selection['name'] == 'get-tickets'
        assert args['limitedNum'] == 0
        assert 'earliestStartTime' not in args
        unavailable = [train('G100', stock='无', origin=args['fromStation'], dest=args['toStation'], day=args['date']) for _ in range(20)]
        direct = train('G200', departure, arrival, origin=args['fromStation'], dest=args['toStation'], day=args['date'])
        return result(unavailable + [direct])
    evidence = await query_round_trip(Requirements(**REQ), CATALOG, call)
    selected = [j for j in evidence.values['railway']['journeys'] if j['recommended']]
    assert len(selected) == 2
    assert all(j['segments'][0]['train_code'] == 'G200' for j in selected)


@pytest.mark.asyncio
@pytest.mark.parametrize('stock,expected_transfer', [('有', False), ('1', True)])
async def test_independent_query_checks_direct_before_model_transfer(stock, expected_transfer):
    calls = []
    class Model:
        rounds = 0
        async def json(self, instruction, data):
            self.rounds += 1
            if self.rounds == 1:
                return {'calls': [{'service': 'railway-12306', 'name': 'get-interline-tickets',
                                  'arguments': {'date': REQ['departure'], 'fromStation': '保定东', 'toStation': '北京丰台'}}]}
            assert 'G123' in ''.join(data['observations'])
            return {'done': True, 'calls': []}
    gateway = ToolGateway(Model())
    async def call(configs, selection, emit, domain):
        calls.append(selection)
        if selection['name'] == 'get-stations-code-in-city':
            return result([])
        if selection['name'] == 'get-tickets':
            return result([train(dest='北京丰台', stock=stock)])
        return result([{'ticketList': [train(dest='高碑店东'), train('G456', '11:00', '13:00', origin='高碑店东', dest='北京丰台')]}])
    gateway.call = call
    tools = [{'id': 'railway-12306', 'allowed_tools': [t['name'] for t in CATALOG],
              'discovered': CATALOG}]
    evidence = await gateway.execute({'capability': 'traffic', 'tools': tools, 'task_id': 'query',
        'inputs': {'kind': 'service_query', 'question': '查询保定东到北京丰台单程车次，出行2人'}}, None, lambda *a, **k: None)
    assert any(c['name'] == 'get-interline-tickets' for c in calls) is expected_transfer
    assert any(r['tool'] == 'get-tickets' for r in evidence.values['responses'])
    assert all(c['arguments'].get('date', REQ['departure']) == REQ['departure'] for c in calls)
