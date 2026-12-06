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
    return re.sub(r'[\s·•,，。;；]+','',value or '')


def short_admin(value):
    key=text_key(value)
    for suffix in ('特别行政区','自治区','地区','省','市','县','区','盟'):
        if key.endswith(suffix):return key[:-len(suffix)]
    return key


def scenic_base(label):
    key=text_key(label)
    for suffix in SCENIC_SUFFIXES:
        if key.endswith(suffix):return key[:-len(suffix)]
    return key


def match_score(name,row):
    query=text_key(name);label=text_key(row.get('name'))
    if not query or not label:return 0
    variants={label,scenic_base(label)}
    alias=row.get('alias')
    if isinstance(alias,str):variants.update(text_key(item) for item in re.split(r'[,，;；/]',alias) if item.strip())
    score=0
    for value in variants:
        if query==value:score=max(score,100)
        elif value.endswith(query):score=max(score,90)
        elif value.startswith(query):score=max(score,85)
        elif query in value:score=max(score,70)
        elif value and value in query:score=max(score,60)
    province=short_admin(row.get('pname') or row.get('province'))
    city=short_admin(row.get('cityname') or row.get('city'))
    district=short_admin(row.get('adname') or row.get('district'))
    qualified={province+city+district+text_key(row.get('name')),city+district+text_key(row.get('name')),
        province+city+text_key(row.get('name')),city+text_key(row.get('name')),district+text_key(row.get('name'))}
    qualified={value for value in qualified if value and value!=text_key(row.get('name'))}
    if any(query==value or query.endswith(value) for value in qualified):score+=180
    if score and str(row.get('typecode','')).startswith('11'):score+=15
    if score and row.get('level') in ('AAAAA','AAAA','AAA','AA','A'):score+=5
    return score


@lru_cache(maxsize=1)
def city_provinces():
    result={}
    for values in city_names().values():
        for province,city in values:result.setdefault(short_admin(city),province)
    return result


def province_for_city(city):
    return city_provinces().get(short_admin(city),'')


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
        if not match_score(name,{**row,'name':label}):continue
        if kind=='area' and row.get('level') not in ('市','地级市','区','县','区县','县级市','开发区','地区','自治州','盟','直辖市'):
            continue
        key=(province,city,district,label,str(row.get('id') or row.get('location') or ''))
        candidates[key]=DestinationLocation(input_name=name,name=label,province=province,city=city,district=district,kind=kind,source='高德地图')
    return list(candidates.values())


async def call_map_tool(tool,arguments,configs,catalog,gateway):
    if not any(item['name']==tool for item in catalog):return None
    call={'service':'amap-official','name':tool,'arguments':arguments}
    try:
        validate_calls({'calls':[call]},catalog)
        raw=await asyncio.wait_for(gateway.call(configs,call,lambda *args,**kw:None,'spots'),8)
        return unpack(raw)
    except (ExecutionError,TimeoutError,ValueError,httpx.HTTPError,BaseExceptionGroup):
        return None


async def enrich_poi(name,row,configs,catalog,gateway):
    merged=dict(row)
    if not merged.get('city') and merged.get('id'):
        detail=await call_map_tool('maps_search_detail',{'id':merged['id']},configs,catalog,gateway)
        if isinstance(detail,dict):merged.update(detail)
    province=merged.get('pname') or merged.get('province') or province_for_city(merged.get('city') or merged.get('cityname') or '')
    city=merged.get('cityname') or merged.get('city') or ''
    district=merged.get('adname') or merged.get('district') or ''
    if not province and merged.get('location'):
        reverse=await call_map_tool('maps_regeocode',{'location':merged['location']},configs,catalog,gateway)
        if isinstance(reverse,dict):
            province=reverse.get('province') or province
            city=reverse.get('city') or city
            district=reverse.get('district') or district
    if not province or not city or not isinstance(merged.get('name'),str):return None
    return DestinationLocation(input_name=name,name=merged['name'],province=province,city=city,
        district=district if isinstance(district,str) else '',kind='spot',source='高德地图')


def clarification(name,locations):
    regions='、'.join(dict.fromkeys(item.region for item in locations[:4]))
    return None,f'「{name}」匹配到多个地点（{regions}）。请补充省市及地点全名，再确认行程。'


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
    search=await call_map_tool('maps_text_search',{'keywords':name},allowed,catalog,gateway)
    if isinstance(search,dict):
        rows=[]
        for index,row in enumerate(map_rows(search,'pois')):
            score=match_score(name,row)
            if score:rows.append((score,index,row))
        rows.sort(key=lambda item:(-item[0],item[1]))
        resolved={}
        for score,index,row in rows[:8]:
            location=await enrich_poi(name,row,allowed,catalog,gateway)
            if location:
                key=(location.province,location.city,location.district,location.name)
                resolved[key]=(score,location,row)
        matches=sorted(resolved.values(),key=lambda item:-item[0])
        if matches:
            best_score,best,best_row=matches[0]
            other=next((item for item in matches[1:] if (item[1].province,item[1].city)!=(best.province,best.city)),None)
            if other is None:return best,None
            other_score,other_location,_=other
            if best_score>=other_score+40 or (str(best_row.get('typecode','')).startswith('11') and best_score>=other_score):
                return best,None
            return clarification(name,[best,other_location])
    geo=await call_map_tool('maps_geo',{'address':name},allowed,catalog,gateway)
    if isinstance(geo,dict):
        matches=map_locations(name,geo,'maps_geo')
        if len(matches)==1:return matches[0],None
        if matches:return clarification(name,matches)
    return None,f'暂时无法核实「{name}」的归属。请补充省、市或自治州及地点全名，也可以先选择已知城市。'
