"""Road geometry for the map reader; never changes the saved itinerary."""
import asyncio
import hashlib
import json
import logging
import math
import os
from urllib.parse import urlsplit

import httpx

from .store import now


def read_points(value):
    if not isinstance(value,str):return []
    points=[]
    for pair in value.split(';'):
        try:lon,lat=map(float,pair.split(','))
        except (TypeError,ValueError):return []
        if not math.isfinite(lon) or not math.isfinite(lat) or not -180<=lon<=180 or not -85<=lat<=85:return []
        if not points or points[-1]!=[lon,lat]:points.append([lon,lat])
    return points


def route_geometry(value,mode):
    route=value.get('route',{})
    paths=route.get('transits' if mode=='transit' else 'paths') or []
    if not paths:return None
    chosen=paths[0];parts=[]
    def append_steps(steps,kind='road'):
        for step in steps:
            points=read_points(step.get('polyline'))
            if len(points)<2:continue
            actual='ferry' if '轮渡' in str(step.get('instruction','')) or step.get('walk_type') in ('30',30) else kind
            if parts and parts[-1]['kind']==actual and parts[-1]['points'][-1]==points[0]:parts[-1]['points'].extend(points[1:])
            else:parts.append({'kind':actual,'points':points})
    if mode=='transit':
        for segment in chosen.get('segments',[]):
            append_steps(segment.get('walking',{}).get('steps',[]))
            lines=segment.get('bus',{}).get('buslines') or []
            if lines:
                line=lines[0]
                append_steps([line],'ferry' if '轮渡' in str(line.get('type','')) else 'transit')
    else:append_steps(chosen.get('steps',[]))
    if not parts:return None
    def amount(key):
        try:return int(float(chosen.get(key)))
        except (TypeError,ValueError,OverflowError):return None
    return {'parts':parts,'mode':mode,'distance_meters':amount('distance'),'duration_seconds':amount('duration')}


class RoadbookRouteResolver:
    def __init__(self,store):
        self.store=store;self.slots=asyncio.Semaphore(3);self.locks={}

    async def geometry(self,origin,destination,mode,city,cityd,config):
        tool='maps_direction_'+('transit_integrated' if mode=='transit' else mode)
        if tool not in config.get('allowed_tools',[]):return None
        key=hashlib.sha256(json.dumps([1,origin,destination,mode,city,cityd]).encode()).hexdigest()
        async with self.locks.setdefault(key,asyncio.Lock()):
            try:return self.store.get('route_paths',key)
            except KeyError:pass
            secret=os.getenv(config.get('credential_env') or '','')
            if not secret or config.get('auth_mode')!='amap_key' or urlsplit(config.get('url','')).hostname!='mcp.amap.com':return None
            params={'origin':','.join(f'{v:.6f}' for v in origin),'destination':','.join(f'{v:.6f}' for v in destination)}
            if mode=='transit':params.update(city=city,cityd=cityd)
            endpoint='transit/integrated' if mode=='transit' else mode
            # MCP directions omit polylines. Use the same authorized Amap key
            # server-side for the corresponding read-only Web Service endpoint.
            logging.getLogger('httpx').setLevel(logging.WARNING)
            async with self.slots:
                async with httpx.AsyncClient(timeout=12) as client:
                    response=await client.get('https://restapi.amap.com/v3/direction/'+endpoint,params={**params,'key':secret})
                    response.raise_for_status();value=response.json()
            geometry=route_geometry(value,mode) if value.get('status')=='1' else None
            if not geometry:return None
            return self.store.put('route_paths',{'id':key,**geometry,'provider':'amap-official','queried_at':now()})

    async def enrich(self,data):
        config=next((c for c in self.store.list('tools') if c['id']=='amap-official' and c.get('enabled') and c.get('status')=='connected'),None)
        if not data or not config:return
        async def connect(previous,stop):
            try:
                city=previous.get('city') or data.get('destination','')
                cityd=stop.get('city') or data.get('destination','')
                mode=stop.get('travel_mode') or 'walking'
                if mode not in ('walking','driving','transit'):return
                row=await self.geometry(previous['point'],stop['point'],mode,city,cityd,config)
                if row:stop['route_from_previous']={k:v for k,v in row.items() if k!='id'}|{'from_id':previous['id'],'source_id':row['id']}
            except Exception:pass  # Keep an explicitly marked order line when routing is unavailable.
        from .route_map import itinerary_stops
        tasks=[]
        for day in data.get('days',[]):
            stops=itinerary_stops({'days':[day]})
            for previous,stop in zip(stops,stops[1:]):
                if previous.get('point') and stop.get('point') and previous['point']!=stop['point']:
                    tasks.append(asyncio.create_task(connect(previous,stop)))
        if tasks:
            _,pending=await asyncio.wait(tasks,timeout=30)
            for task in pending:task.cancel()
            if pending:await asyncio.gather(*pending,return_exceptions=True)
