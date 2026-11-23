"""Evaluate data-only result predicates; unknown is a separate execution path."""
import math


def result_view(result,req):
    view=dict(result or {})
    if not result or result.get('source_type')=='unknown' or result.get('values',{}).get('failure'):
        return None
    if hasattr(req,'destination'):
        from .weather_risk import analyze,forecast_rows,city_key
        weather=analyze([result],req)
        rows=[r for r in forecast_rows([result]) if city_key(r['city'])==city_key(req.weather_area) and str(req.departure)<=r['date']<=str(req.returning)]
        valid_dates={r['date'] for r in rows if all(isinstance(r.get(p+'weather'),str) and r[p+'weather'].strip() for p in ('day','night'))}
        complete=bool(rows) and not weather['missing_dates'] and all(r['date'] in valid_dates for r in rows)
        high=any(r['level']=='high' for r in [*weather['risks'],*weather['alerts']])
        # No forecast/partial coverage cannot establish absence of high risk.
        view['weather']={'high_risk':True if high else False if complete else None,
            'forecast_complete':complete,
            'missing_dates':weather['missing_dates'],'alert_status':weather['alert_status']}
    return view


def evaluate(guard,result,req):
    view=result_view(result,req);value=view;found=view is not None
    for part in guard['path'].split('.'):
        if isinstance(value,dict) and part in value:value=value[part]
        elif isinstance(value,list) and part.isdigit() and int(part)<len(value):value=value[int(part)]
        else:found=False;value=None;break
    op=guard['operator'];expected=guard.get('expected')
    known=found and value is not None
    selected=None
    if view is not None and op=='exists':selected=known
    elif known:
        if op in ('eq','ne'):
            same=type(value) is type(expected) or type(value) in (int,float) and type(expected) in (int,float)
            if same:selected=(value==expected) if op=='eq' else value!=expected
        elif op in ('gt','gte','lt','lte') and type(value) in (int,float) and math.isfinite(value):
            selected={'gt':lambda:value>expected,'gte':lambda:value>=expected,'lt':lambda:value<expected,'lte':lambda:value<=expected}[op]()
        elif op=='contains' and isinstance(value,(str,list,dict)):
            if isinstance(value,str) and isinstance(expected,str):selected=expected in value
            elif isinstance(value,list):selected=any(type(v) is type(expected) and v==expected for v in value)
            elif isinstance(value,dict) and isinstance(expected,str):selected=expected in value
    branch='unknown' if selected is None else 'true' if selected else 'false'
    return {'branch':branch,'observed':value if known else None,'reason':'结果缺失、类型不适用或查询失败' if selected is None else '按前置任务结果判断',
        'source_evidence_id':(result or {}).get('id')}
