"""Read-only Amap rental shop lookup and route-based ranking."""

import json
import re

from .adapters import validate_calls
from .contracts import Evidence, Task
from .errors import describe
from .local_routes import find_values, route_minutes, unpack
from .railway import evidence_rail
from .store import now, uid
from .timing import station_key


def attach_task(tasks, req):
    if not req.rental_car:
        return tasks
    existing = {task.task_id for task in tasks}
    task_id = 'rental_stores'
    while task_id in existing:
        task_id += '-extra'
    return [*tasks, Task(task_id=task_id, capability='rental',
                         dependencies=[task.task_id for task in tasks if task.capability=='traffic'],
                         requirement_version=req.version)]


def point_of(row):
    value = row.get('location')
    if not isinstance(value, str):
        return None
    try:
        lon, lat = map(float, value.split(','))
    except ValueError:
        return None
    return value if -180 <= lon <= 180 and -90 <= lat <= 90 else None


def pois(value):
    return [row for key in ('pois', 'results') for rows in find_values(value, key) if isinstance(rows, list)
            for row in rows if isinstance(row, dict)]


def rail_anchors(journeys):
    result = {}
    for journey in journeys:
        if not journey.recommended or not journey.segments:
            continue
        if journey.direction == 'outbound':
            leg = journey.segments[-1]
            result['pickup'] = (leg.to_station, leg.arrival)
        else:
            leg = journey.segments[0]
            result['dropoff'] = (leg.from_station, leg.departure)
    return result


async def query_stores(gateway, assignment, req, catalog, emit):
    deps = [*assignment.get('dependency_results', {}).values(), *assignment['inputs'].get('prior_traffic', [])]
    trusted = [item for item in deps if item.get('source_type') == 'real']
    journeys, _ = evidence_rail(trusted)
    anchors = rail_anchors(journeys) if req.transport_mode == 'rail' else {
        'pickup': (req.origin, None), 'dropoff': (req.origin, None),
    }
    city = (req.destination_location.city if req.destination_location else req.destination) if req.transport_mode == 'rail' else req.origin
    results, failures, cache = [], [], {}
    tools = {tool['name']: tool for tool in catalog}

    async def call(name, args):
        tool = tools.get(name)
        if not tool:
            return {}, None
        key = (name, json.dumps(args, sort_keys=True, ensure_ascii=False))
        if key in cache:
            return cache[key]
        request = {'service': tool['service'], 'name': name, 'arguments': args}
        try:
            validate_calls({'calls': [request]}, catalog)
            raw = await gateway.call(assignment['tools'], request, emit, 'rental')
            ref = f'rental-query-{len(results) + 1}'
            results.append({'ref': ref, 'tool': name, 'arguments': args, 'result': raw.model_dump(mode='json'), 'queried_at': now()})
            cache[key] = (unpack(raw), ref)
        except Exception as error:
            code = describe(error)['code']
            failures.append({'tool': name, 'code': code})
            emit('rental.lookup_unavailable', 'rental', 'running', '部分门店或接驳数据未能取得', tool=name, error_code=code)
            cache[key] = ({}, None)
        return cache[key]

    rules = ' '.join([*req.hard_constraints, *req.preferences])
    walk_limits = [int(item) for item in re.findall(r'步行.{0,6}(?:不超过|最多|上限|不多于)\s*(\d+)\s*分钟', rules)]

    async def locate(row):
        if point := point_of(row):
            return point, None
        if not isinstance(row.get('id'), str) or not row['id']:
            return None, None
        detail, ref = await call('maps_search_detail', {'id': row['id']})
        points = {point_of({'location': location}) for location in find_values(detail, 'location')} - {None}
        return (next(iter(points)), ref) if len(points) == 1 else (None, ref)

    async def search(phase, anchor, when):
        # Station coordinates come from an exact station POI, never a city centroid.
        center = None
        if req.transport_mode == 'rail':
            station = station_key(anchor) + '站'
            found, _ = await call('maps_text_search', {'keywords': station, 'city': city, 'citylimit': True})
            exact = [row for row in pois(found) if station_key(str(row.get('name', ''))) == station_key(anchor)]
            railway = [row for row in exact if str(row.get('typecode', '')) == '150200' or '火车站' in str(row.get('type', ''))]
            points = set()
            for row in (railway or exact)[:3]:
                point, _ = await locate(row)
                if point:points.add(point)
            center = next(iter(points)) if len(points) == 1 else None

        target = '汽车租赁' if phase == 'pickup' else '汽车租赁还车'
        if center:
            data, search_ref = await call('maps_around_search', {'keywords': target, 'location': center, 'radius': '4000'})
            if not pois(data) and phase == 'dropoff':
                data, search_ref = await call('maps_around_search', {'keywords': '汽车租赁', 'location': center, 'radius': '4000'})
        else:
            data, search_ref = {}, None
        if not pois(data):
            data, search_ref = await call('maps_text_search', {'keywords': f'{anchor} 租车' if center else '汽车租赁', 'city': city, 'citylimit': True})

        stores = []
        seen = set()
        for row in pois(data):
            name, address = row.get('name'), row.get('address')
            if not isinstance(name, str) or not name.strip():
                continue
            category = str(row.get('typecode') or '')
            label = str(row.get('type') or '')
            if not (category.startswith('01090') or '汽车租赁' in label or re.search('租车|汽车租赁|还车点', name)):
                continue
            if phase == 'pickup' and (category == '010901' or '还车点' in name):
                continue
            if category and not category.startswith('01090') and '汽车租赁' not in label:
                continue
            identity = row.get('id') or (name, point_of(row))
            if identity in seen:
                continue
            seen.add(identity)
            point, detail_ref = await locate(row)
            stores.append({'name': name, 'address': address if isinstance(address, str) else '', 'point': point,
                           'poi_id': row.get('id'), 'search_ref': search_ref, 'detail_ref': detail_ref})
            if len(stores) == 4:
                break

        for store in stores:
            links = []
            if center and store['point']:
                origin, destination = (center, store['point']) if phase == 'pickup' else (store['point'], center)
                walk, ref = await call('maps_direction_walking', {'origin': origin, 'destination': destination})
                minutes = route_minutes(walk)
                if minutes is not None and (not walk_limits or minutes <= min(walk_limits)):
                    links.append({'mode': '步行', 'minutes': minutes, 'route_ref': ref})
                # A returned mode must fit the explicit constraints. Unknown segments stay unranked.
                if not walk_limits and not re.search('不坐公交|不坐地铁|不乘公共交通', rules):
                    transit, ref = await call('maps_direction_transit_integrated', {'origin': origin, 'destination': destination, 'city': city, 'cityd': city})
                    if (minutes := route_minutes(transit)) is not None:
                        links.append({'mode': '公共交通', 'minutes': minutes, 'route_ref': ref})
                if not re.search('不打车|不坐出租|不乘出租|只乘公交|全程公共交通', rules):
                    drive, ref = await call('maps_direction_driving', {'origin': origin, 'destination': destination})
                    if (minutes := route_minutes(drive)) is not None:
                        links.append({'mode': '驾车参考（不含候车）', 'minutes': minutes, 'route_ref': ref})
            store['options'] = sorted(links, key=lambda link: link['minutes'])
            comparable = [link for link in links if link['mode'] in ('步行', '公共交通')]
            store['rank_minutes'] = min((link['minutes'] for link in comparable), default=None)
        stores.sort(key=lambda item: (item['rank_minutes'] is None, item['rank_minutes'] or 0))
        return {'anchor': anchor, 'anchor_point': center, 'rail_time': when.isoformat() if when else None, 'stores': stores[:3]}

    sections = {}
    for phase, (anchor, when) in anchors.items():
        sections[phase] = await search(phase, anchor, when)
    count = sum(len(section['stores']) for section in sections.values())
    missing = ['门店库存、实时报价、营业时间、取还车办理耗时和异店还车条件待核实。']
    if not count:
        missing.append('本次没有查到可列出的租车门店候选。')
    emit('rental.candidates_checked', 'rental', 'success' if count else 'running',
         f'已查到 {count} 个取还车候选，租金和库存待核实' if count else '未获得可列出的门店候选，保留待确认')
    return Evidence(id=uid(), source_type='real' if count else 'unknown', provider='amap-rental-lookup', queried_at=now(),
                    values={'rental': sections, 'rental_queries': results, 'errors': failures}, missing=missing)


def report_lines(plan, evidence):
    if not plan.requirements.rental_car:
        return []
    from .report import table
    lines = ['## 租车门店与取还车接驳']
    final_anchors = rail_anchors(plan.rail_journeys)
    for phase, title in [('pickup', '取车候选'), ('dropoff', '还车候选')]:
        lines.append('### ' + title)
        section = next((values['rental'][phase] for item in reversed(evidence)
                        for values in [item.get('values', {}) if isinstance(item, dict) else item.values]
                        if phase in values.get('rental', {})), None)
        actual = final_anchors.get(phase)
        if plan.requirements.transport_mode == 'rail' and (
                not actual or not section or station_key(section['anchor']) != station_key(actual[0])):
            lines.append('最终车站与已查询的门店锚点未能对应，需按最终车站重新核对。')
            continue
        if not section or not section['stores']:
            lines.append('本次未取得可用门店候选，可补充具体取还车地点后重新核对。')
            continue
        direction = f"{section['anchor']} → 门店" if phase == 'pickup' else f"门店 → {section['anchor']}"
        if section['anchor_point']:
            lines.append(f'接驳方向为 {direction}。按高德查询到的步行及公交耗时排序，驾车仅作补充参考。')
        else:
            lines.append(f"在 {section['anchor']} 区域找到以下门店。具体接驳起终点待确认，暂不按耗时排序。")
        rows = []
        for store in section['stores']:
            routes = ' / '.join(f"{option['mode']}约 {option['minutes']} 分钟" for option in store['options'])
            rows.append([store['name'], store['address'] or '地址待核实', routes or '接驳耗时待核实'])
        if actual:
            label = '列车抵达时间' if phase == 'pickup' else '返程列车出发时间'
            lines.append(f"{label}为 {actual[1]:%m-%d %H:%M}。请按接驳、门店办理及进站预留推算可行的取还车时间。")
        lines += table(['门店', '地址', '高德路线估计'], rows)
    lines.append('门店数据来自高德地点搜索。表中的时间为接驳估计，取还车办理和候车等待需另行预留；车源、租金、营业时间以及异店还车待确认。租金未计入已知费用小计。')
    return lines
