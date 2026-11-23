import asyncio, os, sys
from pathlib import Path
import httpx
from dotenv import load_dotenv
ROOT=Path(__file__).resolve().parents[1]
load_dotenv(ROOT/'.env')
RAIL_READONLY={'get-current-date','get-stations-code-in-city','get-station-code-of-citys','get-station-code-by-names','get-station-by-telecode','get-tickets','get-interline-tickets','get-train-route-stations'}
AMAP_READONLY={'maps_regeocode','maps_geo','maps_ip_location','maps_weather','maps_search_detail','maps_direction_bicycling','maps_direction_walking','maps_direction_driving','maps_direction_transit_integrated','maps_distance','maps_text_search','maps_around_search'}
async def main():
 async with httpx.AsyncClient(base_url='http://127.0.0.1:8000/api',timeout=50) as c:
  async def request(method,url,**kwargs):
   r=await c.request(method,url,**kwargs)
   if r.is_error: raise RuntimeError(f'API {r.status_code}: {url}')
   return r.json()
  existing={t['id']:t for t in await request('GET','/tools')}
  for id,name,url,credential,auth,caps,allowed in [('railway-12306','12306 铁路查询（开源本地服务）','http://127.0.0.1:12305/mcp','','bearer',['traffic'],RAIL_READONLY),('amap-official','高德地图（官方 MCP）','https://mcp.amap.com/mcp','AMAP_API_KEY','amap_key',['traffic','hotel','weather','spots','food'],AMAP_READONLY)]:
   old=existing.get(id)
   config=old or dict(id=id,name=name,url=url,credential_env=credential,auth_mode=auth,capabilities=caps,enabled=False,allowed_tools=[])
   config=await request('PUT','/tools/'+id,json=config)
   if credential and not os.getenv(credential):
    print(id+': configured; waiting for '+credential);continue
   connected=await request('POST','/tools/'+id+'/connect')
   if connected['status']!='connected': raise RuntimeError(id+': connection/discovery failed')
   names={t['name'] for t in connected['discovered']}
   if id=='railway-12306' and not RAIL_READONLY<=names: raise RuntimeError('Unexpected railway schema')
   connected['allowed_tools']=(old['allowed_tools'] if old and old['allowed_tools'] else sorted(names & allowed))
   connected['enabled']=old['enabled'] if old and old['allowed_tools'] else True
   await request('PUT','/tools/'+id,json=connected)
   print(id+': connected; '+str(len(connected['allowed_tools']))+' authorized read-only tools')
asyncio.run(main())
