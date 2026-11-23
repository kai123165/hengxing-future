"""Extract successful facts when the model cannot format the final answer."""
from datetime import datetime,timezone,timedelta
import re
from .weather import weather_reply
from .contracts import WeatherQuery
from .railway import payload_dict

LABELS={'traffic':'交通','weather':'天气','hotel':'住宿','spots':'景点','food':'餐饮'}

def fallback_reply(evidence):
    sections=[]
    for item in evidence:
        values=item.get('values',{});responses=values.get('responses',[]);domain=values.get('capability')
        stamp=item.get('queried_at','')
        try: stamp=datetime.fromisoformat(stamp.replace('Z','+00:00')).astimezone(timezone(timedelta(hours=8))).strftime('%Y-%m-%d %H:%M（北京时间）')
        except (ValueError,TypeError): pass
        if domain=='weather' or any(r.get('tool')=='maps_weather' for r in responses):
            city=next((r.get('arguments',{}).get('city') for r in responses if r.get('tool')=='maps_weather'),'目的地') or '目的地'
            date=re.search(r'\d{4}-\d{2}-\d{2}',values.get('question',''))
            try: sections.append(weather_reply(WeatherQuery(city=city,date=date[0] if date else None),[item]));continue
            except RuntimeError: pass
        lines=['### '+LABELS.get(domain,'专项')+'查询结果']
        if domain=='traffic':
            rows=[];seen=set()
            for response in responses:
                if response.get('tool') not in ('get-tickets','get-interline-tickets'):continue
                for row in payload_dict(response.get('result',{})) or []:
                    if not isinstance(row,dict):continue
                    for leg in row.get('ticketList') or [row]:
                        if not isinstance(leg,dict) or not leg.get('start_train_code'):continue
                        key=tuple(str(leg.get(k,'')) for k in ('start_train_code','start_date','from_station','to_station','start_time'))
                        if key not in seen:seen.add(key);rows.append(leg)
            if rows:
                clean=lambda v:str(v if v not in (None,'') else '未返回').replace('|','／').replace('\n',' ')[:150]
                lines+=['| 日期 | 车次 | 出发站 → 到达站 | 出发 → 到达 | 席别、单人单程票价与余票 |','|---|---|---|---|---|']
                for row in rows[:12]:
                    seats='；'.join(clean(s.get('seat_name'))+'：'+('价格未返回' if s.get('price') is None else '¥'+clean(s['price']))+'，余票'+clean(s.get('num')) for s in row.get('prices',[]) if isinstance(s,dict)) or '未返回'
                    lines.append('| '+' | '.join([clean(row.get('start_date')),clean(row.get('start_train_code')),clean(row.get('from_station'))+' → '+clean(row.get('to_station')),clean(row.get('start_time'))+' → '+clean(row.get('arrive_time')),seats])+' |')
            else: lines.append('本次未查到可核实的班次，可调整日期或站点后重试。')
        else: lines.append('已取得查询返回内容，暂未完成文字整理。')
        lines.append('来源：'+('铁路查询服务' if domain=='traffic' else '已授权查询服务')+'；查询时间：'+stamp+'。')
        if values.get('errors'): lines.append('部分后续步骤未完成，以上仅包含已查到的信息。')
        sections.append('\n\n'.join(lines))
    return '\n\n'.join(sections)
