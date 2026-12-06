"""Locate complete roadbook stops using authorized map queries, without replanning."""
import asyncio
import hashlib
import json
import re

from .adapters import tool_catalog,validate_calls
from .places import candidates,canonical
from .opening_hours import _records
from .store import now


def itinerary_stops(data):
    return [stop for day in (data or {}).get('days',[]) for stop in day.get('stops',[])
            if stop.get('map_visible',True)]


def place_key(city,name):
    return hashlib.sha256(json.dumps([city.removesuffix('市'),canonical(name)],ensure_ascii=False).encode()).hexdigest()


def matching_rows(rows,name,city):
    rows=[row for row in rows if (row.get('cityname') or row.get('city') or city).removesuffix('市')==city.removesuffix('市')]
    exact=[row for row in rows if canonical(row['name'])==canonical(name)]
    if exact:rows=exact
    else:
        def core(value):
            value=canonical(value)
            prefix=city.removesuffix('市')
            if prefix and value.startswith(prefix):value=value[len(prefix):].removeprefix('市')
            return re.sub(r'(风景名胜区|旅游景区|风景区|景区)$','',value)
        rows=[row for row in rows if core(row['name'])==core(name)]
    return rows


def match_place(rows,name,city):
    rows=matching_rows(rows,name,city)
    points={row['point'] for row in rows}
    return rows[0] if len(points)==1 else None


class RouteMapResolver:
    def __init__(self,store,gateway):
        self.store=store
        self.gateway=gateway
        self.locks={}
        from .roadbook_routes import RoadbookRouteResolver
        self.roads=RoadbookRouteResolver(store)

    async def locate(self,city,name,configs,catalog):
        key=place_key(city,name)
        async with self.locks.setdefault(key,asyncio.Lock()):
            try:return self.store.get('route_places',key)
            except KeyError:pass
            tool=next((t for t in catalog if t['service']=='amap-official' and t['name']=='maps_text_search'),None)
            if not tool:return None
            call={'service':tool['service'],'name':tool['name'],'arguments':{'keywords':name,'city':city,'citylimit':True}}
            validate_calls({'calls':[call]},catalog)
            result=await asyncio.wait_for(self.gateway.call(configs,call,lambda *args,**kwargs:None,'spots'),15)
            raw=result.model_dump(mode='json')
            source={'id':key,'source_type':'real','values':{'responses':[{'arguments':call['arguments'],'result':raw}]}}
            row=match_place(candidates([source]),name,city)
            responses=source['values']['responses']
            if not row and any(t['service']==tool['service'] and t['name']=='maps_search_detail' for t in catalog):
                choices=matching_rows([r for r in _records(raw) if isinstance(r.get('id'),str) and isinstance(r.get('name'),str)],name,city)
                sights=[r for r in choices if str(r.get('typecode','')).startswith(('11','14'))]
                stations=[r for r in choices if str(r.get('typecode','')).startswith('1502')]
                venues=[r for r in choices if not str(r.get('typecode','')).startswith(('18','19'))]
                choices=(stations if name.endswith('站') else sights) or venues or choices
                identities={r['id'] for r in choices}
                if len(identities)==1:
                    detail_call={'service':tool['service'],'name':'maps_search_detail','arguments':{'id':next(iter(identities))}}
                    validate_calls({'calls':[detail_call]},catalog)
                    details=await asyncio.wait_for(self.gateway.call(configs,detail_call,lambda *args,**kwargs:None,'spots'),15)
                    responses.append({'arguments':{'city':city,**detail_call['arguments']},'result':details.model_dump(mode='json')})
                    row=match_place(candidates([source]),name,city)
            if not row:return None
            entry={'id':key,'query_city':city,'query_name':name,'name':row['name'],'city':row['city'],
                   'point':list(map(float,row['point'].split(','))),'place_type':row.get('typecode',''),'queried_at':now(),'request':call,'responses':responses}
            return self.store.put('route_places',entry)

    async def resolve(self,data):
        from copy import deepcopy
        result=deepcopy(data)
        stops=itinerary_stops(result)
        known={}
        for stop in stops:
            if stop.get('point'):
                key=place_key(stop.get('city') or result.get('destination',''),stop['name'])
                known.setdefault(key,set()).add(tuple(stop['point']))
        for stop in stops:
            key=place_key(stop.get('city') or (result or {}).get('destination',''),stop['name'])
            if stop.get('point') is None and stop.get('locatable',True) and len(known.get(key,set()))==1:
                stop['point']=list(next(iter(known[key])))
        missing=[s for s in stops if s.get('point') is None and s.get('locatable',True)]
        configs=[c for c in self.store.list('tools') if c.get('enabled') and c.get('status')=='connected']
        catalog=tool_catalog('spots',configs)
        queries={}
        for stop in missing:
            city=stop.get('city') or (result or {}).get('destination','')
            if city and stop.get('name'):queries[place_key(city,stop['name'])]=(city,stop['name'])
        async def lookup(key,city,name):
            try:return key,await self.locate(city,name,configs,catalog)
            except Exception:return key,None  # A failed map provider must not prevent reading the roadbook.
        tasks=[asyncio.create_task(lookup(key,*query)) for key,query in queries.items()]
        done,pending=await asyncio.wait(tasks,timeout=35) if tasks else (set(),set())
        for task in pending:task.cancel()
        if pending:await asyncio.gather(*pending,return_exceptions=True)
        found=dict(task.result() for task in done)
        for stop in missing:
            city=stop.get('city') or (result or {}).get('destination','')
            row=found.get(place_key(city,stop['name']))
            if row:
                stop['point']=row['point']
                stop['coordinate_source']={'id':row['id'],'provider':'amap-official','name':row['name'],'queried_at':row['queried_at']}
                if stop.get('kind') in ('breakfast','lunch','dinner') and row.get('place_type','').startswith('05'):
                    stop.update(location_scope='venue',location_note='',place_kind='meal')
        await self.roads.enrich(result)
        return {'map_data':result,'located':sum(s.get('point') is not None for s in stops),'total':len(stops),
                'unresolved':[s['name'] for s in stops if s.get('point') is None]}
