"""Read-only intercity driving routes; timetable facts never apply to self-drive trips."""
from decimal import Decimal, InvalidOperation
import json
import math

from .contracts import Cost, DrivingJourney, Evidence
from .errors import ExecutionError
from .store import now, uid

MAX_SINGLE_DRIVE_SECONDS = 10 * 3600


def payload(result):
    structured = getattr(result, 'structuredContent', None)
    if isinstance(structured, dict): return structured
    for part in result.content:
        if getattr(part, 'type', None) == 'text':
            try:
                value = json.loads(part.text)
                if isinstance(value, dict): return value
            except (ValueError, TypeError): pass
    return {}


def _integer(value):
    try:
        number = float(value)
    except (TypeError, ValueError): return None
    return int(number) if math.isfinite(number) and number >= 0 else None


def _tolls_cents(value):
    if value in (None, ''): return None
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError): return None
    if not amount.is_finite() or amount < 0: return None
    return int(amount * 100)


def geocode_point(value):
    locations = []
    def visit(item):
        if isinstance(item, dict):
            point = item.get('location')
            if isinstance(point, str) and ',' in point: locations.append(point)
            for child in item.values(): visit(child)
        elif isinstance(item, list):
            for child in item: visit(child)
    visit(value)
    valid = set()
    for point in locations:
        try: lon, lat = map(float, point.split(','))
        except (TypeError, ValueError): continue
        if math.isfinite(lon) and math.isfinite(lat) and -180 <= lon <= 180 and -90 <= lat <= 90: valid.add(point)
    return next(iter(valid)) if len(valid) == 1 else None


def parse_route(value):
    route = value.get('route', value) if isinstance(value, dict) else {}
    rows = route.get('paths') if isinstance(route, dict) else None
    if not isinstance(rows, list): rows = [route] if isinstance(route, dict) else []
    candidates = []
    for row in rows:
        if not isinstance(row, dict): continue
        cost = row.get('cost') if isinstance(row.get('cost'), dict) else {}
        duration = _integer(row.get('duration') if row.get('duration') is not None else cost.get('duration'))
        distance = _integer(row.get('distance') if row.get('distance') is not None else cost.get('distance'))
        if duration is None or duration <= 0 or distance is None: continue
        toll_raw = row.get('tolls') if row.get('tolls') is not None else cost.get('tolls')
        candidates.append(dict(distance_meters=distance, duration_seconds=duration,
            tolls_cents=_tolls_cents(toll_raw),
            toll_distance_meters=_integer(row.get('toll_distance') if row.get('toll_distance') is not None else cost.get('toll_distance')),
            polyline=str(row.get('polyline') or '')))
    return min(candidates, key=lambda row: (row['duration_seconds'], row['distance_meters'])) if candidates else None


async def query_round_trip(req, catalog, call):
    names = {tool['name'] for tool in catalog if tool['service'] == 'amap-official'}
    if not {'maps_geo', 'maps_direction_driving'} <= names:
        raise ExecutionError('NO_AUTHORIZED_TOOL', 'traffic')
    responses = []
    async def invoke(name, args):
        selected = {'service': 'amap-official', 'name': name, 'arguments': args}
        from .adapters import validate_calls
        validate_calls({'calls': [selected]}, catalog)
        try:
            result = await call(selected)
        except Exception as error:
            raise ExecutionError('DRIVING_ROUTE_UNAVAILABLE', 'traffic', tool=name) from error
        responses.append({'service': 'amap-official', 'tool': name, 'arguments': args,
                          'result': result.model_dump(mode='json')})
        return payload(result)

    origin = req.origin.strip()
    location = req.destination_location
    destination = location.name if location else req.destination.strip()
    origin_raw = await invoke('maps_geo', {'address': origin})
    destination_raw = await invoke('maps_geo', {'address': destination})
    origin_point, destination_point = geocode_point(origin_raw), geocode_point(destination_raw)
    if not origin_point or not destination_point:
        raise ExecutionError('DRIVING_LOCATION_UNRESOLVED', 'traffic', tool='maps_geo')

    evidence_id, stamp = uid(), now()
    journeys = []
    for direction, day, start, end, start_point, end_point in (
        ('outbound', str(req.departure), origin, destination, origin_point, destination_point),
        ('return', str(req.returning), destination, origin, destination_point, origin_point),
    ):
        raw = await invoke('maps_direction_driving', {'origin': start_point, 'destination': end_point})
        route = parse_route(raw)
        if not route: raise ExecutionError('DRIVING_ROUTE_UNAVAILABLE', 'traffic', tool='maps_direction_driving')
        journeys.append(DrivingJourney(id=f'{evidence_id}-{direction}', direction=direction,
            origin=start, destination=end, origin_point=start_point, destination_point=end_point,
            queried_at=stamp, evidence_id=evidence_id, **route))
    notes = [
        '往返均以本次高德地理编码结果作为起终点；城市级地点可能对应道路或城市中心，请按实际地址复核。',
        '驾驶时长来自路线查询估计，不含出发准备、用餐、休息、加油、排队和临时交通管制。',
        '过路费只在路线结果明确返回时计入；油费、停车费及临时费用未取得报价，需另行核实。',
    ]
    return Evidence(id=evidence_id, source_type='real', provider='amap-official', queried_at=stamp,
        applicable_dates=[str(req.departure), str(req.returning)],
        values={'responses': responses, 'driving': {'journeys': [j.model_dump(mode='json') for j in journeys], 'notes': notes}},
        missing=['高德驾驶路线为查询时估计，实际路况、限行、停车和费用可能变化。'])


def evidence_driving(evidence):
    journeys, notes = [], []
    for item in evidence:
        values = item.values if isinstance(item, Evidence) else item.get('values', {})
        driving = values.get('driving', {})
        journeys.extend(DrivingJourney.model_validate(row) for row in driving.get('journeys', []))
        notes.extend(driving.get('notes', []))
    return journeys, list(dict.fromkeys(notes))


def round_trip(journeys):
    chosen = {}
    for journey in journeys:
        if journey.recommended:
            if journey.direction in chosen: return None
            chosen[journey.direction] = journey
    return (chosen['outbound'], chosen['return']) if set(chosen) == {'outbound', 'return'} else None


def long_drives(journeys):
    return [journey for journey in journeys if journey.recommended and journey.duration_seconds > MAX_SINGLE_DRIVE_SECONDS]


def duration_text(seconds):
    minutes = math.ceil(seconds / 60)
    hours, rest = divmod(minutes, 60)
    return f'{hours} 小时' + (f' {rest} 分钟' if rest else '')


def distance_text(meters):
    return f'{meters / 1000:.1f} 公里' if meters >= 1000 else f'{meters} 米'


def driving_costs(req, evidence):
    journeys, _ = evidence_driving(evidence)
    selected = [journey for journey in journeys if journey.recommended]
    complete = len(selected) == 2 and all(journey.tolls_cents is not None for journey in selected)
    tolls = sum(journey.tolls_cents or 0 for journey in selected)
    refs = list(dict.fromkeys(journey.evidence_id for journey in selected))
    costs = [Cost(id='driving_tolls', label='往返自驾过路费', category='local_transport', basis='total',
        quantity=1, unit_cents=tolls if complete else None, reliability='real' if complete else 'unknown', evidence_ids=refs),
        Cost(id='driving_fuel_parking', label='自驾油费与停车费', category='local_transport', basis='total',
        quantity=1, reliability='unknown')]
    return costs


def driving_sections(plan):
    journeys = plan.driving_journeys
    if not journeys:
        return ['> **自驾路线待补全**\n> 本次尚未取得可核实的往返驾驶路线，不能把“开车去”当作已确认的交通方案。']
    lines = []
    for direction, label in (('outbound', '去程'), ('return', '返程')):
        journey = next((item for item in journeys if item.direction == direction and item.recommended), None)
        lines.append('### ' + label + '驾驶路线')
        if not journey:
            lines.append('> 本方向暂无可核实路线，请重新查询后再安排出发时间。')
            continue
        toll = '待核实' if journey.tolls_cents is None else f'¥{journey.tolls_cents / 100:,.2f}'
        lines.append(f'- **{journey.origin} → {journey.destination}**：约 {distance_text(journey.distance_meters)}，驾驶约 {duration_text(journey.duration_seconds)}，过路费 {toll}。')
        lines.append('- 路线时间为地图查询估计，不含休息、加油、停车和临时管制；出发前按实际地址和最新路况复核。')
    if plan.driving_query_notes: lines += ['### 路线查询说明', *['- ' + note for note in plan.driving_query_notes]]
    return lines
