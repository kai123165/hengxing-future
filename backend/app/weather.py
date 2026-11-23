import json
from .contracts import WeatherQuery


def weather_reply(query: WeatherQuery, evidence):
    forecasts=[]; city=query.city; queried_at=''
    for item in evidence:
        queried_at=item.get('queried_at','')
        for response in item.get('values',{}).get('responses',[]):
            if response.get('tool')!='maps_weather': continue
            for block in response.get('result',{}).get('content',[]):
                if block.get('type')!='text': continue
                try: data=json.loads(block.get('text',''))
                except (ValueError,TypeError): continue
                if not isinstance(data,dict): continue
                city=data.get('city') or city
                raw=data.get('forecasts',[])
                if not isinstance(raw,list): continue
                for f in raw:
                    if not isinstance(f,dict): continue
                    if isinstance(f.get('casts'),list):
                        city=f.get('city') or city
                        forecasts.extend(x for x in f['casts'] if isinstance(x,dict))
                    else: forecasts.append(f)
    forecasts=[f for f in forecasts if f.get('date')]
    if not forecasts: raise RuntimeError('WEATHER_DATA_UNAVAILABLE')
    dates=sorted({str(f['date']) for f in forecasts})
    lines=[f'{city}天气（来源：高德，真实查询）']
    if query.date:
        forecasts=[f for f in forecasts if str(f['date'])==str(query.date)]
        if not forecasts:
            return f'暂无{city} {query.date} 的预报，当前预报范围为 {dates[0]} 至 {dates[-1]}（未覆盖该日）。\n查询时间：{queried_at}'
    def val(f,key):return str(f.get(key) if f.get(key) not in (None,'') else '未提供')
    for f in forecasts:
        lines.append(f'{f["date"]}：白天{val(f,"dayweather")}，夜间{val(f,"nightweather")}；温度 {val(f,"nighttemp")}～{val(f,"daytemp")}℃；白天风向{val(f,"daywind")}，风力{val(f,"daypower")}。')
    lines.append(f'查询时间：{queried_at}')
    return '\n'.join(lines)
