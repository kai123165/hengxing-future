"""Deterministic planning rules, not official meteorological warning thresholds."""
import json
import re
from datetime import date,datetime,time,timedelta,timezone

CHINA=timezone(timedelta(hours=8))
HIGH=('暴雨','暴雪','雷暴','雷阵雨','台风','飓风','冰雹','龙卷风','冻雨','道路结冰','强沙尘暴')
CAUTION=('大雨','大雪','中雨','中雪','雨夹雪','沙尘暴','浓雾')
OUTDOOR=re.compile('登山|爬山|徒步|露营|漂流|游船|轮渡|冲浪|潜水|骑行|滑雪|赶海|海边|海岸|沙滩|栈道|户外|草原|观日出|步行游览|散步|慢行')
INDOOR=re.compile('博物馆|美术馆|图书馆|科技馆|展览馆|室内|酒店|住处|餐厅|用餐|餐饮|咖啡馆|电影院|商场')
EXPOSED=re.compile('登山|爬山|徒步|露营|漂流|游船|轮渡|冲浪|潜水|骑行|滑雪|赶海|海边|海岸|沙滩|栈道|草原|观日出')

def city_key(value): return re.sub(r'\s+','',str(value or '')).removesuffix('市').removesuffix('县')

def decoded(response):
    result=response.get('result',{})
    if isinstance(result.get('structuredContent'),dict): yield result['structuredContent']
    for block in result.get('content',[]):
        if block.get('type')!='text': continue
        try: value=json.loads(block.get('text',''))
        except (ValueError,TypeError): continue
        if isinstance(value,dict): yield value

def forecast_rows(evidence):
    seen=set()
    for ev in evidence:
        if ev.get('source_type')!='real': continue
        for response in ev.get('values',{}).get('responses',[]):
            if response.get('tool',response.get('name'))!='maps_weather': continue
            for data in decoded(response):
                root=data.get('data',data)
                if not isinstance(root,dict):continue
                forecasts=root.get('forecasts',[])
                if not isinstance(forecasts,list):continue
                for forecast in forecasts:
                    if not isinstance(forecast,dict):continue
                    city=forecast.get('city') or root.get('city') or response.get('arguments',{}).get('city') or ''
                    for row in forecast.get('casts',[]) if isinstance(forecast.get('casts'),list) else [forecast]:
                        if not isinstance(row,dict):continue
                        try: day=date.fromisoformat(str(row.get('date','')))
                        except ValueError:continue
                        key=(ev['id'],city,str(day),json.dumps(row,sort_keys=True,ensure_ascii=False))
                        if key in seen:continue
                        seen.add(key)
                        yield {**row,'city':city,'date':str(day),'evidence_id':ev['id'],'queried_at':ev.get('queried_at')}

def phenomena(text,power,temp):
    text=str(text or '')
    high=[word for word in HIGH if word in text]
    caution=[word for word in CAUTION if word in text]
    if '大风' in text:caution.append('大风')
    # A range such as 5-6 uses the upper forecast level; <=3 stays level 3.
    levels=[int(n) for n in re.findall(r'\d+',str(power or ''))]
    wind=max(levels,default=0)
    if wind>=8:high.append(f'{wind}级大风')
    elif wind>=6:caution.append(f'{wind}级大风')
    try:
        temperature=float(temp)
        if temperature>=40:high.append('高温')
        elif temperature>=35:caution.append('高温')
        elif temperature<=-20:caution.append('严寒')
    except (TypeError,ValueError):pass
    return ('high',list(dict.fromkeys(high))) if high else ('caution',list(dict.fromkeys(caution))) if caution else ('normal',[])

def stamp(value):
    try:
        parsed=datetime.fromisoformat(str(value).replace('Z','+00:00'))
        return parsed.astimezone(CHINA) if parsed.utcoffset() is not None else None
    except (TypeError,ValueError):return None

def analyze(evidence,req=None):
    evidence=[e.model_dump(mode='json') if hasattr(e,'model_dump') else e for e in evidence]
    rows=list(forecast_rows(evidence));risks=[]
    for row in rows:
        if req and (city_key(row['city'])!=city_key(req.weather_area) or not str(req.departure)<=row['date']<=str(req.returning)):continue
        for period in ('day','night'):
            level,hazards=phenomena(row.get(period+'weather'),row.get(period+'power'),row.get(period+'temp'))
            if level!='normal':risks.append(dict(city=row['city'],date=row['date'],period=period,level=level,hazards=hazards,evidence_id=row['evidence_id'],source='forecast'))
    alerts=[];statuses=[];attributions=[];checked_dates=[]
    for ev in evidence:
        value=ev.get('values',{}).get('weather_alerts')
        if not isinstance(value,dict):continue
        city=value.get('city','')
        if req and city_key(city)!=city_key(req.weather_area):continue
        status=value.get('status','unavailable')
        if status=='checked' and ev.get('source_type')!='real':status='unavailable'
        statuses.append(status);attributions.extend(v for v in (value.get('attributions') or []) if isinstance(v,str))
        if status!='checked':continue
        checked_at=stamp(ev.get('queried_at'))
        if checked_at:checked_dates.append(str(checked_at.date()))
        raw=value.get('alerts',[])
        if not isinstance(raw,list):continue
        message=lambda a:a.get('messageType') if isinstance(a.get('messageType'),dict) else {}
        superseded={str(x) for a in raw if isinstance(a,dict) for x in (message(a).get('supersedes') or [])}
        for a in raw:
            if not isinstance(a,dict) or message(a).get('code')=='cancel' or str(a.get('id')) in superseded:continue
            start=stamp(a.get('onsetTime') or a.get('effectiveTime') or a.get('issuedTime'))
            end=stamp(a.get('expireTime'));queried=stamp(ev.get('queried_at'))
            if end and queried and end<=queried:continue
            if not start:continue
            if end and end<=start:continue
            # Missing expiry does not imply that today's alert lasts through a future trip.
            last=end.date() if end else start.date()
            if req and (last<req.departure or start.date()>req.returning):continue
            if req and end and end<=datetime.combine(req.departure,time(),CHINA):continue
            event_type=a.get('eventType') if isinstance(a.get('eventType'),dict) else {}
            event=str(event_type.get('name') or a.get('headline') or '天气预警')
            severity=a.get('severity','unknown');color=(a.get('color') if isinstance(a.get('color'),dict) else {}).get('code','unknown')
            level='high' if severity in ('severe','extreme') or color in ('orange','red') or any(w in event for w in HIGH) else 'caution'
            alerts.append(dict(city=city,start=start.isoformat(),end=end.isoformat() if end else None,date=str(start.date()),
                level=level,hazards=[event],source='official_alert',evidence_id=ev['id'],headline=a.get('headline',event),
                instruction=a.get('instruction',''),severity=severity,color=color,issuer=a.get('senderName',''),
                must_postpone=severity=='extreme' or color=='red',time_bounds_known=end is not None))
    missing=[]
    if req:
        covered={r['date'] for r in rows if city_key(r['city'])==city_key(req.weather_area)}
        missing=[str(req.departure+timedelta(days=i)) for i in range((req.returning-req.departure).days+1) if str(req.departure+timedelta(days=i)) not in covered]
    return dict(risks=risks,alerts=alerts,missing_dates=missing,alert_status='checked' if 'checked' in statuses else statuses[0] if statuses else 'not_configured',alert_checked_dates=sorted(set(checked_dates)),attributions=list(dict.fromkeys(attributions)))

def exposure(activity):
    text=activity.title+' '+activity.location
    # A model cannot bypass a mountain/shore activity by labelling it indoor.
    if OUTDOOR.search(text):return 'outdoor'
    if activity.rail_segment_id:return 'transit'
    if INDOOR.search(text):return 'indoor'
    if re.search('铁路|高铁|列车|进站|接驳|乘车|车站',text):return 'transit'
    return activity.weather_exposure

def overlaps(activity,risk):
    start=activity.start.astimezone(CHINA) if activity.start.utcoffset() is not None else activity.start.replace(tzinfo=CHINA)
    end=activity.end.astimezone(CHINA) if activity.end.utcoffset() is not None else activity.end.replace(tzinfo=CHINA)
    if risk['source']=='official_alert':
        begin=stamp(risk['start']);finish=stamp(risk['end']) if risk['end'] else datetime.combine(begin.date()+timedelta(days=1),time(),CHINA)
        return start<finish and end>begin
    # Daily forecasts do not establish an exact hourly safe window.
    day=date.fromisoformat(risk['date'])
    begin=datetime.combine(day,time(),CHINA);finish=begin+timedelta(days=1)
    return start<finish and end>begin

def validate_weather(plan,req,evidence):
    assessment=analyze(evidence,req);issues=[]
    def add(code,status,detail):issues.append(dict(code=code,status=status,detail=detail))
    if assessment['missing_dates']:add('WEATHER_COVERAGE_UNKNOWN','unknown','缺少目的地天气预报的日期：'+'、'.join(assessment['missing_dates']))
    if assessment['alert_status']!='checked':add('WEATHER_ALERTS_UNAVAILABLE','unknown','官方天气预警尚未查询成功，不能据此判断没有预警。')
    elif not assessment['alert_checked_dates'] or str(req.returning)>max(assessment['alert_checked_dates']):add('WEATHER_FUTURE_ALERTS_UNKNOWN','unknown','已查询的是当前有效预警，不能据此确认未来出行日期没有预警。')
    for risk in assessment['alerts']:
        if risk['must_postpone']:add('WEATHER_EXTREME_ALERT','fail',risk['headline']+'：停止自动发布出行安排，需确认改期或取消。')
        if not risk['time_bounds_known']:add('WEATHER_ALERT_TIME_UNKNOWN','unknown',risk['headline']+'缺少失效时间，不能视为已解除。')
    for a in plan.activities:
        city=city_key(a.city or req.weather_area);kind=exposure(a)
        location=req.destination_location
        if location and (location.name in a.location or (location.district and location.district in a.location)):
            city=city_key(req.weather_area)
        for risk in [*assessment['risks'],*assessment['alerts']]:
            if city!=city_key(risk['city']) or not overlaps(a,risk):continue
            detail=f'{a.id}（{a.title}）：'+('、'.join(risk['hazards']))+'。'
            if risk['level']=='high' and kind in ('outdoor','unknown'):
                add('WEATHER_ACTIVITY_CONFLICT','fail',detail+'取消或替换该活动，不能只增加“注意安全”的备注；日预报不能用来推断同日某小时安全。')
            elif risk['level']=='caution' and kind=='outdoor' and EXPOSED.search(a.title+' '+a.location):
                add('WEATHER_EXPOSED_ACTIVITY','fail',detail+'当前规划规则要求取消临水、登山等暴露活动或换为室内安排。')
            elif kind=='transit' and risk['level']=='high':
                add('WEATHER_TRANSPORT_UNCONFIRMED','unknown',detail+'交通运行情况未核实，不可推断正常运行或停运。')
            elif not a.weather_precautions:
                add('WEATHER_ADAPTATION_MISSING','fail',detail+'补充具体防护、接驳和调整措施。')
    assessment['issues']=list({(i['code'],i['detail']):i for i in issues}.values())
    return assessment

def query_notice(evidence,query):
    assessment=analyze(evidence)
    requests=[r.question for r in query.requests if r.capability=='weather'] if hasattr(query,'requests') else [query.city+(' '+str(query.date) if query.date else '')]
    messages=[]
    for risk in assessment['risks']:
        if risk['level']!='high':continue
        applicable=[q for q in requests if city_key(risk['city']) in q]
        if not applicable:continue
        if not any(not re.findall(r'\d{4}-\d{2}-\d{2}',q) or risk['date'] in q for q in applicable):continue
        messages.append(f'⚠️ {risk["city"]} {risk["date"]}'+('白天' if risk['period']=='day' else '夜间')+'预计'+ '、'.join(risk['hazards'])+'，不宜安排非必要户外活动。')
    for alert in assessment['alerts']:
        if not any(city_key(alert['city']) in q for q in requests):continue
        days=[date.fromisoformat(d) for q in requests for d in re.findall(r'\d{4}-\d{2}-\d{2}',q)]
        start=stamp(alert['start']);end=stamp(alert['end']) if alert['end'] else start.replace(hour=23,minute=59,second=59)
        if days and not any(start.date()<=day<=end.date() for day in days):continue
        messages.append('⚠️ '+alert['headline']+'。'+alert['instruction'])
    if assessment['alert_status']!='checked' and any('预警' in q for q in requests):messages.append('官方预警暂未查询成功，无法确认是否存在预警。')
    if assessment['alerts']:
        messages.extend(assessment['attributions'])
    return '\n\n'.join(dict.fromkeys(messages))
