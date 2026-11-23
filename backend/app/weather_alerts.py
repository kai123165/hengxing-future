"""Optional official alerts via QWeather; no credentials means unavailable, not clear."""
import os
import re
import httpx
from .contracts import Evidence
from .store import uid,now
from .weather_risk import city_key,forecast_rows,stamp

async def fetch_alerts(city):
    host=os.getenv('QWEATHER_API_HOST','').strip().removeprefix('https://').rstrip('/')
    key=os.getenv('QWEATHER_API_KEY','');token=os.getenv('QWEATHER_JWT','')
    status='not_configured';values={'city':city,'status':status,'alerts':[],'attributions':[]}
    if host and (key or token):
        # Only this provider's assigned API hosts are accepted; credentials stay in headers.
        if not re.fullmatch(r'[a-zA-Z0-9-]+(?:\.(?:re|fe))?\.qweatherapi\.com',host):
            values['status']='invalid_config'
        else:
            headers={'Authorization':'Bearer '+token} if token else {'X-QW-Api-Key':key}
            try:
                async with httpx.AsyncClient(timeout=12,follow_redirects=False) as client:
                    geo=await client.get('https://'+host+'/geo/v2/city/lookup',params={'location':city,'range':'cn','number':10,'lang':'zh'},headers=headers)
                    geo.raise_for_status();body=geo.json()
                    if not isinstance(body,dict) or not isinstance(body.get('location'),list):raise ValueError('invalid location data')
                    candidates=[v for v in body.get('location',[]) if isinstance(v,dict) and (city_key(v.get('name'))==city_key(city) or city_key(v.get('adm2'))==city_key(city))]
                    # Do not silently pick one of several homonymous cities.
                    groups={(v.get('adm1'),v.get('adm2')) for v in candidates}
                    if body.get('code')!='200' or not candidates or len(groups)!=1:raise ValueError('ambiguous location')
                    point=next((v for v in candidates if city_key(v.get('name'))==city_key(city)),candidates[0])
                    lat,lon=float(point['lat']),float(point['lon'])
                    if not -90<=lat<=90 or not -180<=lon<=180:raise ValueError('invalid coordinates')
                    response=await client.get(f'https://{host}/weatheralert/v1/current/{lat:.2f}/{lon:.2f}',params={'lang':'zh','localTime':'true'},headers=headers)
                    response.raise_for_status();body=response.json()
                    if not isinstance(body,dict) or not isinstance(body.get('alerts'),list) or not isinstance(body.get('metadata'),dict):raise ValueError('invalid alert data')
                    if not body['alerts'] and body['metadata'].get('zeroResult') is not True:raise ValueError('unconfirmed empty response')
                    if any(not isinstance(a,dict) or not stamp(a.get('onsetTime') or a.get('effectiveTime') or a.get('issuedTime')) for a in body['alerts']):raise ValueError('invalid alert time')
                    values.update(status='checked',alerts=body['alerts'],attributions=body['metadata'].get('attributions',[]),latitude=lat,longitude=lon)
            except (httpx.HTTPError,ValueError,TypeError,KeyError):values['status']='unavailable'
    return Evidence(id=uid(),source_type='real' if values['status']=='checked' else 'unknown',provider='qweather-alerts',queried_at=now(),
        values={'weather_alerts':values},missing=[] if values['status']=='checked' else ['官方天气预警未查询成功。'],url='https://www.qweather.com/').model_dump(mode='json')

async def enrich(evidence,emit,destination=None):
    cities=[destination] if destination else list(dict.fromkeys(r['city'] for r in forecast_rows(evidence) if r['city']))[:8]
    result=[]
    for city in cities:
        emit('weather.alerts_checking','weather','running','检查'+city+'天气预警接入状态')
        item=await fetch_alerts(city);result.append(item)
        status=item['values']['weather_alerts']['status']
        emit('weather.alerts_checked','weather','success' if status=='checked' else 'running',city+('官方天气预警查询完成' if status=='checked' else '官方预警暂不可用，继续检查已取得的预报'))
    return result
