import asyncio, os
from .contracts import ToolConfig
from .adapters import discover

RAIL_READONLY={'get-current-date','get-stations-code-in-city','get-station-code-of-citys','get-station-code-by-names','get-station-by-telecode','get-tickets','get-interline-tickets','get-train-route-stations'}
AMAP_READONLY={'maps_regeocode','maps_geo','maps_ip_location','maps_weather','maps_search_detail','maps_direction_bicycling','maps_direction_walking','maps_direction_driving','maps_direction_transit_integrated','maps_distance','maps_text_search','maps_around_search'}

async def bootstrap(store):
    existing={t['id']:t for t in store.list('tools')}
    for id,name,url,credential,auth,caps,allowed in [('railway-12306','12306 铁路查询（开源本地服务）','http://127.0.0.1:12305/mcp','','bearer',['traffic'],RAIL_READONLY),('amap-official','高德地图（官方 MCP）','https://mcp.amap.com/mcp','AMAP_API_KEY','amap_key',['traffic','hotel','weather','spots','food'],AMAP_READONLY)]:
        old=existing.get(id)
        config=old or ToolConfig(id=id,name=name,url=url,credential_env=credential,auth_mode=auth,capabilities=caps).model_dump()
        if credential and not os.getenv(config['credential_env']):
            config['status']='configured'; store.put('tools',config); continue
        try:
            tools=await asyncio.wait_for(discover(config),12)
            names={t['name'] for t in tools}
            if id=='railway-12306' and not RAIL_READONLY<=names: raise ValueError('Unexpected railway tools')
            config.update(discovered=tools,status='connected')
            if not old or not old['allowed_tools']:
                config['allowed_tools']=sorted(names & allowed);config['enabled']=True
            else: config['allowed_tools']=[t for t in old['allowed_tools'] if t in names]
        except Exception:
            config['status']='error'
        store.put('tools',config)
