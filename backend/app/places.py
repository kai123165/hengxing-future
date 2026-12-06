"""Resolve planning labels to POIs already returned by authorized queries."""
import re

from .contracts import PlaceReference
from .opening_hours import _records


def canonical(name):
    return re.sub(r'[\s（）()]','',name)


def candidates(evidence):
    result={}
    for source in evidence:
        source=source.model_dump(mode='json') if hasattr(source,'model_dump') else source
        if source.get('source_type')!='real':continue
        values=source.get('values',{})
        responses=values.get('responses',[]) or [values]
        for response in responses:
            hint=response.get('arguments',{}).get('city','')
            for row in _records(response.get('result',{})):
                name,point=row.get('name'),row.get('location')
                if not isinstance(name,str) or not isinstance(point,str):continue
                try:
                    lon,lat=map(float,point.split(','))
                except (ValueError,TypeError):continue
                if not (-180<=lon<=180 and -90<=lat<=90):continue
                city=row.get('cityname') or row.get('city') or hint
                if not isinstance(city,str):continue
                result[name,city,point]=dict(name=name,city=city,point=point,evidence_id=source['id'],
                    address=row.get('address',''),kind=str(row.get('type','')),typecode=str(row.get('typecode','')))
    return list(result.values())


def ground_model_sources(plan,evidence,previous=None):
    """The compiler binds provenance; the model selects places and activities."""
    sources=[e.model_dump(mode='json') if hasattr(e,'model_dump') else e for e in evidence]
    known={e['id'] for e in sources}
    old_activities={a['id']:a for a in (previous or {}).get('activities',[])}
    old_costs={c['id']:c for c in (previous or {}).get('costs',[])}
    for activity in plan.activities:
        old=old_activities.get(activity.id,{})
        identity=('location','city','rail_segment_id','driving_journey_id')
        same=all(old.get(key)==getattr(activity,key) for key in identity)
        activity.evidence_ids=[ref for ref in old.get('evidence_ids',[]) if ref in known] if same else []
        activity.place_reference=None
    for cost in plan.costs:
        old=old_costs.get(cost.id,{})
        same=all(old.get(key)==getattr(cost,key) for key in ('label','category','basis','unit_cents'))
        cost.evidence_ids=[ref for ref in old.get('evidence_ids',[]) if ref in known] if same else []
    plan=resolve_places(plan,evidence)
    rail={s.id:j.evidence_id for j in plan.rail_journeys for s in j.segments}
    driving={j.id:j.evidence_id for j in plan.driving_journeys}
    for activity in plan.activities:
        source=rail.get(activity.rail_segment_id) or driving.get(activity.driving_journey_id)
        if source:activity.evidence_ids=list(dict.fromkeys([*activity.evidence_ids,source]))
    return ground_advice_sources(plan,evidence)


def ground_advice_sources(plan,evidence):
    catalog=candidates(evidence)
    for block in [*plan.stay_guide,*plan.dining_guide]:
        text=block.title+' '+block.recommendation+' '+block.tradeoffs
        block.evidence_ids=list(dict.fromkeys(row['evidence_id'] for row in catalog if row['name'] in text))
    return plan


def _hotel(row):
    return row['typecode'].startswith('10') or bool(re.search('住宿|酒店|宾馆|旅馆|客栈|公寓',row['name']+row['kind']))


def _food(row):
    return row['typecode'].startswith('05') or bool(re.search('餐饮|餐厅|饭店|小吃|咖啡|面馆|包子|菜馆',row['name']+row['kind']))


def lodging_alternative(plan, evidence, preflight, *, route_missing=False):
    """Try one distinct same-city hotel whose routes will be checked from scratch."""
    from .budget import is_lodging, quote_key
    from .timing import temporal_anchor
    lodging = [a for a in plan.activities if is_lodging(a) and a.location]
    if not lodging or len({(a.location, a.city) for a in lodging}) != 1:
        return None
    old_name, city = lodging[0].location, lodging[0].city
    user_rules = [*plan.requirements.hard_constraints, *plan.requirements.preferences]
    if any(temporal_anchor(a) for a in lodging) or any(old_name in text for text in user_rules):
        return None
    destination = plan.requirements.destination_location
    city = city or (destination.city if destination else plan.requirements.destination)
    hotels = [row for row in candidates(evidence) if _hotel(row) and row['city'].removesuffix('市')==city.removesuffix('市')]
    if any(row['name'] in rule for row in hotels for rule in user_rules):
        return None
    quotes = {}
    for row in preflight['quotes']:
        if row['category']=='lodging':quotes.setdefault(quote_key(row['location']),row)
    current = quotes.get(quote_key(old_name))
    references={quote_key(row['location']):row['lowest_price_cents']
                for row in preflight.get('hotel_references',[]) if row['lowest_price_cents'] is not None}
    cost_references={quote_key(row['location']):row['cost_reference_cents']
                     for row in preflight.get('hotel_references',[]) if row['cost_reference_cents'] is not None}
    old_reference=references.get(quote_key(old_name))
    old_has_reference=old_reference is not None or quote_key(old_name) in cost_references
    alternatives = []
    for row in hotels:
        if quote_key(row['name'])==quote_key(old_name):continue
        quote = quotes.get(quote_key(row['name']))
        cheaper_same_kind = quote and current and quote['reliability']==current['reliability'] and quote['cap_cents']<current['cap_cents']
        lower_reference=not current and not quote and old_reference is not None and references.get(quote_key(row['name']),old_reference)<old_reference
        fills_reference=not current and not old_has_reference and (quote_key(row['name']) in references or quote_key(row['name']) in cost_references)
        if route_missing or cheaper_same_kind or (quote and not current) or lower_reference or fills_reference:
            alternatives.append((row, quote))
    if not alternatives:return None
    # Among unpriced places prefer a nearby substitute to avoid a new cross-town detour.
    points = [a.place_reference.point for a in lodging if a.place_reference]
    def order(option):
        row, quote = option
        distance = 0
        if points:
            distance = sum((float(a)-float(b))**2 for a,b in zip(points[0].split(','),row['point'].split(',')))
        reference=references.get(quote_key(row['name']))
        cost_reference=cost_references.get(quote_key(row['name']))
        return (quote is None, quote['reliability']!='real' if quote else True,
                quote['cap_cents'] if quote else reference if reference is not None else 10**12,
                cost_reference is None, distance, row['name'])
    row, _ = min(alternatives, key=order)
    replacement = plan.model_copy(deep=True)
    replacement.base = row['name']
    lodging_ids = {a.id for a in lodging}
    for a in replacement.activities:
        if a.location != old_name and a.id not in lodging_ids:continue
        a.title = a.title.replace(old_name,row['name'])
        a.location,a.city = row['name'],row['city']
        a.place_reference = None
        a.transfer_minutes,a.transfer_reliability = None,'unknown'
        a.origin_location=a.destination_location=''
        a.transfer_predecessor_id=None
        a.evidence_ids=[row['evidence_id']]
        a.reservation='住宿尚未预订，入住与寄存条件需确认。'
        a.reason='围绕本次查询到的住宿地点安排，减少重复折返。'
        a.practical_tips=[]
        a.visit_windows=[]
    # Regenerate route text from the verified arcs and remove stale hotel claims.
    replacement.transport_legs=[]
    replacement.transport=[]
    replacement.lodging_food=[]
    replacement.stay_guide=[]
    return replacement


def resolve_places(plan,evidence):
    result=plan.model_copy(deep=True);catalog=candidates(evidence);matched={};hotels={}
    def bind(a,row):
        changed=a.location!=row['name']
        a.location=row['name'];a.city=row['city'] or a.city
        a.place_reference=PlaceReference(name=a.location,city=a.city,point=row['point'],evidence_ids=[row['evidence_id']])
        a.evidence_ids=list(dict.fromkeys([*a.evidence_ids,row['evidence_id']]))
        if changed:
            a.transfer_minutes=None;a.transfer_reliability='unknown'
            a.origin_location=a.destination_location='';a.transfer_predecessor_id=None
        matched[a.id]=row
        if _hotel(row):hotels[a.city.removesuffix('市')]=row
        if re.search('早餐|午餐|晚餐|用餐|简餐',a.title) and not _food(row):
            a.practical_tips=list(dict.fromkeys([*a.practical_tips,'在本地点周边就近用餐，餐馆尚未指定，费用沿用餐饮预算。']))
    for a in result.activities:
        a.place_reference=None
        if a.rail_segment_id:continue
        raw=canonical(a.location)
        lodging=bool(re.search('酒店|住宿|客栈|旅馆',a.location) and re.search('入住|退房|取.*行李|住宿|酒店',a.title))
        meal=bool(re.search('早餐|午餐|晚餐|用餐|简餐',a.title))
        meal_area=meal and bool(re.search('附近|周边|就近',a.location))
        matches=[row for row in catalog if canonical(row['name']) in raw
                 and (not a.city or not row['city'] or a.city.removesuffix('市')==row['city'].removesuffix('市'))
                 and (not lodging or _hotel(row)) and (not meal or meal_area or _food(row) or _hotel(row))]
        if matches:
            longest=max(len(canonical(row['name'])) for row in matches)
            choices=[row for row in matches if len(canonical(row['name']))==longest]
            if len({row['point'] for row in choices})==1:bind(a,choices[0])
    prior=None
    for a in sorted(result.activities,key=lambda item:item.start):
        if a.rail_segment_id:
            prior=None;continue
        city=(a.city or result.requirements.destination).removesuffix('市')
        if a.id not in matched:
            hotel=hotels.get(city)
            if hotel and re.search('酒店|住宿|客栈|旅馆',a.location) and re.search('入住|退房|取.*行李|早餐|住宿|酒店',a.title):
                bind(a,hotel)
            elif prior and prior.start.date()==a.start.date() and prior.place_reference and re.search('早餐|午餐|晚餐|用餐|简餐',a.title) and re.search('附近|周边|就近|餐馆|简餐',a.location):
                row=matched[prior.id]
                bind(a,row)
                a.practical_tips=list(dict.fromkeys([*a.practical_tips,'在本地点周边就近用餐，餐馆尚未指定，费用沿用餐饮预算。']))
        prior=a
    return result
