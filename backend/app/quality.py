"""Versioned fact references, conservative prose reconciliation and repair audit."""
import hashlib,json,re,os

VERSION=1
TRAIN=re.compile(r'(?<![A-Za-z0-9])[GDCZTK]\d{1,6}(?:/[GDCZTK]?\d{1,6})?(?!\d)',re.I)
TIME=re.compile(r'(?<!\d)(?:[01]?\d|2[0-3]):[0-5]\d(?!\d)')

def enabled():return os.getenv('QUALITY_IMPROVEMENTS_ENABLED','1')!='0'

def ledger(plan,evidence):
    sources={e.id:e for e in evidence};rows=[]
    def add(key,value,unit='',refs=(),reliability='confirmed',dates=()):
        rows.append({'id':key,'value':value,'unit':unit,'evidence_ids':list(refs),'reliability':reliability,
            'applicable_dates':list(dates),'queried_at':[sources[r].queried_at for r in refs if r in sources]})
    req=plan.requirements
    for key in ('origin','destination','departure','returning','people','rooms','budget_cents'):
        add('req:'+key,str(getattr(req,key)) if key in ('departure','returning') else getattr(req,key),'cents' if key=='budget_cents' else '')
    for j in plan.rail_journeys:
        for s in j.segments:
            for key in ('train_code','from_station','to_station','departure','arrival'):
                value=getattr(s,key);source=sources.get(j.evidence_id)
                add('rail:'+s.id+':'+key,value.isoformat() if hasattr(value,'isoformat') else value,refs=[j.evidence_id],reliability='snapshot' if source and source.source_type=='real' else 'unknown',dates=[str(s.departure.date())])
    for c in plan.costs:
        add('cost:'+c.id+':total',None if c.unit_cents is None else c.unit_cents*c.quantity,'cents',c.evidence_ids,c.reliability)
    add('budget:listed_total',sum(c.unit_cents*c.quantity for c in plan.costs if c.unit_cents is not None),'cents',reliability='calculated')
    return {'version':VERSION,'plan_version':plan.version,'requirement_version':req.version,
        'digest':hashlib.sha256(plan.model_dump_json().encode()).hexdigest(),'facts':rows}

def rail_sentence(plan):
    chosen=[j for j in plan.rail_journeys if j.recommended]
    return '；'.join(('去程' if j.direction=='outbound' else '返程')+'：'+'，换乘后'.join(
        f'{s.train_code} {s.departure:%m-%d %H:%M} 从{s.from_station}出发，{s.arrival:%H:%M}到{s.to_station}' for s in j.segments) for j in chosen) or '车次与时刻尚待核实，不能将参考出行时间视为已落实班次。'

def reconcile(plan,evidence):
    """Only correct bounded high-risk claims; no extra model or invented observations."""
    p=plan.model_copy(deep=True);changes=[]
    if not enabled():return p,changes
    sources={e.id:e for e in evidence}
    for c in p.costs:
        refs=[sources[r] for r in c.evidence_ids if r in sources]
        if c.category!='rail' and c.reliability=='real' and refs and all(e.provider=='amap-official' for e in refs):
            changes.append({'field':f'costs.{c.id}.reliability','action':'correct_price_scope','before':'real','after':'estimate'})
            c.reliability='estimate'
    facts=ledger(p,evidence)
    refs={r['id']:r for r in facts['facts']}
    known={s.train_code.upper():s for j in p.rail_journeys for s in j.segments}
    req=p.requirements;total=sum(c.unit_cents*c.quantity for c in p.costs if c.unit_cents is not None)
    def text(value,path):
        original=value
        def reference(m):
            f=refs.get(m[1])
            if not f or f['value'] is None:return '待核实'
            return f'¥{f["value"]/100:,.2f}' if f['unit']=='cents' else str(f['value'])
        value=re.sub(r'\{\{fact:([^{}]+)\}\}',reference,value)
        parts=re.split(r'([。；\n])',value)
        for i in range(0,len(parts),2):
            clause=parts[i];codes=[x.upper() for x in TRAIN.findall(clause)]
            bad=any(c not in known for c in codes)
            if codes and not bad:
                times={s.departure.strftime('%H:%M') for c,s in known.items() if c in codes}|{s.arrival.strftime('%H:%M') for c,s in known.items() if c in codes}
                bad=any(t.zfill(5) not in times for t in TIME.findall(clause))
                dates=set(re.findall(r'20\d{2}-\d{2}-\d{2}',clause))
                valid={str(s.departure.date()) for c,s in known.items() if c in codes}|{str(s.arrival.date()) for c,s in known.items() if c in codes}
                bad=bad or bool(dates-valid)
            if bad:parts[i]=rail_sentence(p)
            if re.search('已订好|已订妥|已预订|已预约成功|保证有房|保证有票',parts[i]) and not any(parts[i] in r for r in req.hard_constraints):
                parts[i]='预约与库存状态尚未取得确认，需按实际可订情况落实'
            for pattern,amount,label in [(r'总预算\s*(?:为|是|约|：|:)?\s*[¥￥]?\s*([\d,]+(?:\.\d+)?)\s*元?',req.budget_cents,'总预算'),(r'(?:费用合计|已列费用合计|全程费用合计)\s*(?:为|是|约|：|:)?\s*[¥￥]?\s*([\d,]+(?:\.\d+)?)\s*元?',total,'已列费用合计')]:
                def money(m):return label+f' ¥{amount/100:,.2f}' if round(float(m[1].replace(',',''))*100)!=amount else m[0]
                parts[i]=re.sub(pattern,money,parts[i])
        value=''.join(parts)
        if value!=original:changes.append({'field':path,'action':'reconcile_facts','before':original,'after':value})
        return value
    def walk(value,path):
        if isinstance(value,str):return text(value,path)
        if isinstance(value,list):return [walk(v,f'{path}.{i}') for i,v in enumerate(value)]
        if isinstance(value,dict):return {k:walk(v,f'{path}.{k}') for k,v in value.items()}
        return value
    # Keep source records, activity identity, requirements and numeric fields untouched.
    for field in ('summary','transport','lodging_food','weather_strategy','budget_advice','booking_timeline','transport_legs','daily_guides','stay_guide','dining_guide','trip_tips','checklist'):
        raw=getattr(p,field)
        dumped=[v.model_dump(mode='json') if hasattr(v,'model_dump') else v for v in raw] if isinstance(raw,list) else raw
        updated=walk(dumped,field)
        if updated!=dumped:
            data=p.model_dump(mode='json');data[field]=updated;p=type(p).model_validate(data)
    return p,changes

def must_visit(req):
    return [m[1].strip() for r in [*req.hard_constraints,*req.preferences] for m in re.finditer(r'(?<!不)(?:必去|必须去|一定要去)\s*[：:]?\s*([^，,。；;\n]{2,40})',r)]

def destination_visit(activity, req):
    target=req.destination_location
    if not target or target.kind!='spot' or activity.includes_transfer or activity.rail_segment_id:
        return False
    return target.name in activity.location or target.name in activity.title


def required_activity(a,req):
    return not a.optional or destination_visit(a,req) or any(name in a.title or name in a.location for name in must_visit(req))

def preferences(plan):
    if not enabled():return []
    issues=[];req=plan.requirements;all_rules=[*req.hard_constraints,*req.preferences]
    if req.destination_location and req.destination_location.kind=='spot' and not any(destination_visit(a,req) for a in plan.activities):
        name=req.destination_location.name
        issues.append({'code':'PREFERENCE_VIOLATION','status':'fail','subject_id':'destination:'+name,'detail':f'行程未安排用户的目的地「{name}」的游览，请保留景区或说明无法安排的冲突。'})
    no_climb=any(re.search(r'不(?:要|想|能)?(?:爬山|登山)|禁止登山',r) for r in all_rules)
    for name in must_visit(req):
        if not any(name in a.title or name in a.location for a in plan.activities):
                issues.append({'code':'PREFERENCE_VIOLATION','status':'fail','subject_id':'must_visit:'+name,'detail':f'用户明确要求必去「{name}」，当前活动中未保留，需继续调整方案'})
    for a in plan.activities:
        if no_climb and re.search(r'爬山|登山|徒步登顶|登顶|上山',a.title) and not re.search('取消|不登|不爬|山下',a.title):
            issues.append({'code':'PREFERENCE_VIOLATION','status':'fail','activity_id':a.id,'detail':f'「{a.title}」违反用户不登山的明确要求'})
    if any('少走路' in r or '少步行' in r for r in all_rules):
        for a in plan.activities:
            if a.travel_mode=='walking' and a.transfer_minutes is not None and a.transfer_minutes>45:
                issues.append({'code':'PREFERENCE_REVIEW','status':'unknown','activity_id':a.id,'detail':f'「{a.title}」步行接驳约{a.transfer_minutes}分钟，需优先考虑更少步行的方式；此阈值为规划提示，并非用户指定上限'})
    if any('轻松' in r or '慢节奏' in r for r in all_rules):
        for day in {a.start.date() for a in plan.activities}:
            if sum(a.start.date()==day and not a.includes_transfer and not a.rail_segment_id for a in plan.activities)>7:
                issues.append({'code':'PREFERENCE_REVIEW','status':'unknown','detail':f'{day}活动较密，建议优先删减可选点位以满足轻松节奏'})
    return issues

def audit(before,after,report,changes=(),previous_plan=None):
    def failures(r):return [i for i in (r or {}).get('issues',[]) if i['status']=='fail']
    old=failures(before);new=failures(report);keys=lambda rows:{(i['code'],i['detail']) for i in rows}
    changes=list(changes)
    if previous_plan:
        now=after.model_dump(mode='json')
        for field in ('activities','costs','summary','daily_guides','transport','deferred_activities'):
            if previous_plan.get(field)!=now.get(field):changes.append({'field':field,'action':'agent_revision','before':previous_plan.get(field),'after':now.get(field)})
    return {'version':VERSION,'changes':changes,'before_failures':old,'after_failures':new,
        'resolved':len(keys(old)-keys(new)),'introduced':len(keys(new)-keys(old)),
        'plan_version':after.version,'requirement_version':after.requirement_version}
