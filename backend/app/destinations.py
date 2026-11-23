"""Resolve a travel destination before sending it to planning tools."""
import asyncio
import re
from functools import lru_cache

import httpx

from .adapters import tool_catalog, validate_calls
from .contracts import DestinationLocation
from .errors import ExecutionError
from .knowledge import DEFAULT_SOURCE, SHORT_NAMES, records_from_text
from .local_routes import find_values, unpack

JIUZHAI_SOURCE='https://www.jiuzhai.com/intelligent-service/arrival-mode'
JIUZHAI_SPOTS={'九寨沟','九寨沟景区','九寨沟风景区','九寨沟风景名胜区'}
SCENIC_SUFFIXES=('风景名胜区','旅游度假区','旅游景区','风景区','景区')


def text_key(value):
    return re.sub(r'\s+','',value)


@lru_cache(maxsize=1)
def city_names():
    names={}
    for item in records_from_text(DEFAULT_SOURCE.read_text(encoding='utf-8')):
        name=item['city']
        city=name.removesuffix('市')
        province=item['province']
        for alias in {name,city,city+'市',SHORT_NAMES.get(name,'')}-{''}:
            names.setdefault(alias,[]).append((province,city))
            for prefix in {province,province.removesuffix('省')}:
                if prefix!=alias:names.setdefault(prefix+alias,[]).append((province,city))
    return names


def local_destination(name):
    key=text_key(name).removeprefix('四川省').removeprefix('四川').removeprefix('阿坝藏族羌族自治州').removeprefix('阿坝州')
    if key in JIUZHAI_SPOTS or key in ('九寨沟县','九寨沟县九寨沟景区'):
        spot=key!='九寨沟县'
        return DestinationLocation(input_name=name,name='九寨沟景区' if spot else '九寨沟县',province='四川省',
            city='阿坝藏族羌族自治州',district='九寨沟县',kind='spot' if spot else 'area',station='黄龙九寨',source=JIUZHAI_SOURCE)
    return None


def map_rows(value, key):
    for rows in find_values(value,key):
        if isinstance(rows,list):
            yield from (row for row in rows if isinstance(row,dict))


def map_locations(name, value, tool):
    candidates={}
    for row in map_rows(value,'pois' if tool=='maps_text_search' else 'geocodes'):
        province=row.get('pname') or row.get('province')
        city=row.get('cityname') or row.get('city') or (province if province in ('北京市','上海市','天津市','重庆市') else '')
        district=row.get('adname') or row.get('district') or ''
        if not all(isinstance(part,str) for part in (province,city,district)) or not province or not city:
            continue
        kind='spot' if tool=='maps_text_search' else 'area'
        label=row.get('name') if kind=='spot' else district or city
        if not isinstance(label,str) or not label:continue
        # Keep exact results and qualified names only, not fuzzy search suggestions.
        prefixes={''}
        for p in {province,province.removesuffix('省')}:
            for c in {city,city.removesuffix('市'),SHORT_NAMES.get(city,city)}:
                prefixes.update((p,c,district,p+c,c+district,p+c+district))
        short_label=label.removesuffix('市').removesuffix('县')
        if kind=='spot':
            short_label=next((label.removesuffix(suffix) for suffix in SCENIC_SUFFIXES if label.endswith(suffix)),label)
        if text_key(name) not in {text_key(p+l) for p in prefixes for l in (label,short_label) if l}:
            continue
        if kind=='area' and row.get('level') not in ('市','地级市','区','县','区县','县级市','开发区','地区','自治州','盟','直辖市'):
            continue
        key=(province,city,district,label,str(row.get('id') or row.get('location') or ''))
        candidates[key]=DestinationLocation(input_name=name,name=label,province=province,city=city,district=district,kind=kind,source='高德地图')
    return list(candidates.values())


async def resolve_destination(name, configs, gateway):
    """Return (location, clarification). A known city can use the existing path."""
    local=local_destination(name)
    if local:return local,None
    cities=list(dict.fromkeys(city_names().get(text_key(name),[])))
    if len(cities)==1:
        province,city=cities[0]
        if text_key(name) in (city,city+'市'):return None,None
        return DestinationLocation(input_name=name,name=city,province=province,city=city,kind='area',source='本地城市资料'),None
    allowed=[c for c in configs if c['id']=='amap-official' and c['enabled'] and c['status']=='connected']
    catalog=tool_catalog('spots',allowed)
    for tool,arguments in [('maps_text_search',{'keywords':name}),('maps_geo',{'address':name})]:
        if not any(t['name']==tool for t in catalog):continue
        call={'service':'amap-official','name':tool,'arguments':arguments}
        try:
            validate_calls({'calls':[call]},catalog)
            raw=await asyncio.wait_for(gateway.call(allowed,call,lambda *args,**kw:None,'spots'),8)
            matches=map_locations(name,unpack(raw),tool)
        except (ExecutionError,TimeoutError,ValueError,httpx.HTTPError,BaseExceptionGroup):
            continue
        if len(matches)==1:return matches[0],None
        if matches:
            regions='、'.join(dict.fromkeys(x.region for x in matches[:4]))
            return None,f'「{name}」匹配到多个地点（{regions}）。请补充省市及地点全名，再确认行程。'
    return None,f'暂时无法核实「{name}」的归属。请补充省、市或自治州及地点全名，也可以先选择已知城市。'
