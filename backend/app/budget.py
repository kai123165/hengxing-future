"""Price a trip from scoped, structured evidence before asking for an itinerary."""
import re
from typing import Literal

from pydantic import BaseModel, Field, ValidationError, model_validator

from .contracts import Cost, Evidence, Requirements
from .railway import cheapest_seat, evidence_rail, recommended_rail_cost


NECESSARY = {'lodging': ('住宿', 'room_night'), 'food': ('基本餐饮', 'person_day'),
             'local_transport': ('市内交通与接驳', 'total')}
MONEY = re.compile(r'[¥￥]\s*\d[\d,.]*(?:\s*元)?|\d[\d,.]*\s*元')


class PriceQuote(BaseModel):
    category: Literal['lodging', 'food', 'local_transport', 'tickets']
    label: str = Field(min_length=1, max_length=100)
    destination: str
    departure: str
    returning: str
    people: int
    rooms: int
    location: str = ''
    currency: Literal['CNY']
    basis: Literal['room_night', 'person_day', 'person', 'total']
    unit_cents: int = Field(strict=True, ge=0, le=10_000_000)
    upper_unit_cents: int | None = Field(default=None, strict=True, ge=0, le=10_000_000)
    estimate_basis: str = ''

    @model_validator(mode='after')
    def check_scope(self):
        bases = {'lodging': ('room_night', 'total'), 'food': ('person_day', 'total'),
                 'local_transport': ('total',), 'tickets': ('person', 'total')}
        if self.basis not in bases[self.category]:
            raise ValueError('报价计费口径不适用')
        if self.category in ('lodging', 'tickets') and not self.location.strip():
            raise ValueError('报价缺少具体地点')
        if self.upper_unit_cents is not None and (self.upper_unit_cents < self.unit_cents or not self.estimate_basis.strip()):
            raise ValueError('估算区间必须附依据')
        return self


def quantity(basis, req, nights=None):
    from .validator import cost_quantity
    if basis=='room_night' and nights is not None:return req.rooms*nights
    return cost_quantity(basis, req)


def quote_key(value):
    return re.sub(r'[\s（）()]', '', value).casefold()


def extract_quotes(req, evidence):
    from .journey_time import lodging_nights,round_trip
    journeys=evidence_rail(evidence)[0];pair=round_trip(journeys)
    nights=lodging_nights(req,journeys)
    destination = req.destination_location.city if req.destination_location else req.destination
    quotes = []
    for evidence_item in evidence:
        source = evidence_item if isinstance(evidence_item, Evidence) else Evidence.model_validate(evidence_item)
        if source.source_type not in ('real', 'estimate'):
            continue
        unpriced_providers = {'railway-12306', 'amap-official'}
        payloads = [source.values] if not unpriced_providers.intersection(source.provider.split(',')) else []
        for entry in source.values.get('responses', []):
            content = entry.get('result', {}).get('structuredContent')
            if isinstance(content, dict) and entry.get('service') and entry['service'] not in unpriced_providers:
                payloads.append(content)
        for payload in payloads:
            rows = payload.get('price_quotes', [])
            if not isinstance(rows, list):
                continue
            for row in rows[:40]:
                try:
                    quote = PriceQuote.model_validate(row)
                except ValidationError:
                    continue
                dates=(str(req.departure),str(req.returning))
                if quote.category=='lodging' and pair and nights!=(req.returning-req.departure).days:
                    dates=(str(pair[0].segments[-1].arrival.date()),str(pair[1].segments[0].departure.date()))
                if (quote.destination.removesuffix('市') != destination.removesuffix('市') or
                    (quote.departure, quote.returning, quote.people, quote.rooms) !=
                    (*dates, req.people, req.rooms)):
                    continue
                if source.source_type == 'estimate' and quote.upper_unit_cents is None:
                    continue
                upper = quote.upper_unit_cents if quote.upper_unit_cents is not None else quote.unit_cents
                units = quantity(quote.basis, req,nights)
                quotes.append({**quote.model_dump(), 'evidence_id': source.id,
                               'reliability': 'estimate' if quote.upper_unit_cents is not None else 'real',
                               'low_cents': quote.unit_cents * units, 'cap_cents': upper * units})
    return sorted(quotes, key=lambda q: (q['reliability'] != 'real', q['cap_cents'], q['location'], q['label']))


def rail_rows(req, evidence):
    sources = [item for item in evidence if (item.source_type if isinstance(item, Evidence) else item.get('source_type')) == 'real']
    journeys, _ = evidence_rail(sources)
    total = recommended_rail_cost(journeys, req.people)
    if total:
        return [total]
    costs = []
    for direction, name in [('outbound', '去程铁路'), ('return', '返程铁路')]:
        selected = [journey for journey in journeys if journey.direction == direction and journey.recommended]
        seats = [cheapest_seat(leg, req.people) for leg in selected[0].segments] if len(selected) == 1 else []
        for i, seat in enumerate(seats, 1):
            costs.append(Cost(id=f'rail_{direction}_{i}', label=f'{name}第 {i} 段', basis='person', quantity=req.people,
                              unit_cents=seat.price_cents if seat else None, category='rail',
                              reliability='real' if seat and seat.price_cents is not None else 'unknown',
                              evidence_ids=[selected[0].evidence_id]))
        if not seats:
            costs.append(unknown_cost(f'rail_{direction}', name, 'rail', 'person', req))
    return costs


def unknown_cost(id, label, category, basis, req, activity_ids=None):
    return Cost(id=id, label=label, category=category, basis=basis, quantity=quantity(basis, req),
                reliability='unknown', activity_ids=activity_ids or [])


def summarize(costs, req):
    quoted = sum(c.unit_cents*c.quantity for c in costs if c.unit_cents is not None and c.reliability == 'real')
    estimated = sum(c.unit_cents*c.quantity for c in costs if c.unit_cents is not None and c.reliability == 'estimate')
    unknown = [c.label for c in costs if c.unit_cents is None]
    return {'quoted_cents': quoted, 'estimated_cents': estimated, 'unknown': unknown,
            'remainder_cap_cents': req.budget_cents - quoted - estimated,
            'complete': not unknown, 'budget_cents': req.budget_cents}


def price_cost(id, quote, req, activity_ids=None,nights=None):
    return Cost(id=id, label=quote['label'], category=quote['category'], basis=quote['basis'],
                quantity=max(1,quantity(quote['basis'], req,nights)), unit_cents=quote.get('upper_unit_cents') if quote.get('upper_unit_cents') is not None else quote['unit_cents'],
                reliability=quote['reliability'], evidence_ids=[quote['evidence_id']], activity_ids=activity_ids or [])


def prepare_budget(req: Requirements, evidence):
    from .hotel_data import price_references
    from .journey_time import lodging_nights
    nights=lodging_nights(req,evidence_rail(evidence)[0])
    quotes = extract_quotes(req, evidence)
    if req.transport_mode=='driving':
        from .driving import driving_costs
        transport = driving_costs(req,evidence)
    else:
        transport = rail_rows(req, evidence)
    required = list(transport)
    for category, (label, basis) in NECESSARY.items():
        candidates = [q for q in quotes if q['category'] == category]
        quote = candidates[0] if candidates else None
        if category=='lodging' and nights==0:
            required.append(Cost(id='lodging',label='本轮未安排过夜住宿',category='lodging',basis='total',quantity=1,
                unit_cents=0,reliability='estimate',evidence_ids=[j.evidence_id for j in evidence_rail(evidence)[0] if j.recommended]))
        else:
            cost=price_cost(category, quote, req,nights=nights) if quote else unknown_cost(category, label, category, basis, req)
            cost.quantity=max(1,quantity(cost.basis,req,nights));required.append(cost)
    return {'policy': 'evidence_first', 'nights': nights, 'rooms': req.rooms,
            'people': req.people, 'necessary_costs': [c.model_dump(mode='json') for c in required],
            'quotes': quotes, 'hotel_references':price_references(evidence),
            'allocation': allocate_budget(req, required), **summarize(required, req)}


def allocate_budget(req, costs):
    """Spending targets guide search; they are neither quotes nor proven minima."""
    by_category={c.category:c for c in costs if c.category!='rail'}
    # Leave 40% for daily life before choosing a train. Reconcile this target
    # with any real scoped quotes instead of spending the whole budget on rail.
    weights={'lodging':22 if req.returning>req.departure else 0,'food':10,'local_transport':5,'reserve':3}
    targets=[]
    for category,weight in weights.items():
        cost=by_category.get(category)
        locked=cost is not None and cost.unit_cents is not None
        amount=cost.unit_cents*cost.quantity if locked else req.budget_cents*weight//100
        basis=cost.basis if cost else 'total'
        units=cost.quantity if cost else 1
        targets.append({'category':category,'label':cost.label if cost else '机动预留',
                        'target_cents':amount,'basis':basis,'quantity':units,
                        'unit_target_cents':amount//units if units else 0,'quoted':locked})
    return {'kind':'spending_targets_not_quotes','items':targets,
            'rail_budget_cents':max(0,req.budget_cents-sum(t['target_cents'] for t in targets)),
            'instruction':'控制目标用于寻找候选和限制开支，不是房价、成交价或可行性证明；未知金额仍必须核实，不能计作免费。'}


def budget_signature(plan):
    """Ignore rewritten descriptions and activity IDs when detecting fake savings."""
    return tuple(sorted((c.category,c.label,c.basis,c.quantity,c.unit_cents,tuple(sorted(c.evidence_ids)))
                        for c in plan.costs if c.category not in ('tickets','other')))


def budget_change(before, after):
    old=summarize(before.costs,before.requirements)
    new=summarize(after.costs,after.requirements)
    changes=[]
    for category in sorted({c.category for c in [*before.costs,*after.costs]}):
        first=[c for c in before.costs if c.category==category]
        second=[c for c in after.costs if c.category==category]
        if first==second:continue
        known_before=all(c.unit_cents is not None for c in first)
        known_after=all(c.unit_cents is not None for c in second)
        changes.append({'category':category,'before':[c.model_dump(mode='json') for c in first],
                        'after':[c.model_dump(mode='json') for c in second],
                        'saving_cents':sum(c.unit_cents*c.quantity for c in first)-sum(c.unit_cents*c.quantity for c in second)
                        if known_before and known_after else None})
    return {'before_cents':old['quoted_cents']+old['estimated_cents'],
            'after_cents':new['quoted_cents']+new['estimated_cents'],'changes':changes,
            'unknown_before':old['unknown'],'unknown_after':new['unknown']}


def apply_budget(plan, req, preflight):
    """Rebuild money values after resolving places. Model costs may only nominate ticket links."""
    if not preflight:
        return plan
    plan.budget_preflight = preflight
    quotes = preflight['quotes']
    costs = [Cost.model_validate(c) for c in preflight['necessary_costs'] if c['category'] != 'lodging']
    lodging = {quote_key(a.location) for a in plan.activities if a.location and is_lodging(a)}
    options = [q for q in quotes if q['category'] == 'lodging' and lodging == {quote_key(q['location'])}]
    if preflight['nights']==0:
        costs.extend(Cost.model_validate(c) for c in preflight['necessary_costs'] if c['category']=='lodging')
    else:
        cost=price_cost('lodging', options[0], req,nights=preflight['nights']) if options else unknown_cost('lodging', '住宿', 'lodging', 'room_night', req)
        cost.quantity=quantity(cost.basis,req,preflight['nights']);costs.append(cost)
    ticket_ids = {id for c in plan.costs if c.category == 'tickets' for id in c.activity_ids}
    for activity in plan.activities:
        options = [q for q in quotes if q['category'] == 'tickets' and q['location'] and quote_key(q['location']) == quote_key(activity.location)]
        if not (options or activity.id in ticket_ids or is_visit(activity)):
            continue
        key = f'ticket_{activity.id}'
        cost = price_cost(key, options[0], req, [activity.id]) if options else unknown_cost(
            key, f'{activity.title} · 门票', 'tickets', 'person', req, [activity.id])
        costs.append(cost)
    plan.costs = costs
    # Generated prose must not retain its own estimates alongside the authoritative ledger.
    for activity in plan.activities:
        activity.cost_notes = '金额及来源见预算明细。'
    for guide in [*plan.stay_guide, *plan.dining_guide]:
        guide.price_note = '匹配到的报价及未取得的金额见预算明细。'
        guide.tradeoffs = MONEY.sub('以预算明细为准', guide.tradeoffs)
        guide.recommendation = MONEY.sub('以预算明细为准', guide.recommendation)
    for guide in plan.weather_options:
        guide.cost_impact = MONEY.sub('以预算明细为准', guide.cost_impact)
    for activity in plan.activities:
        activity.reason = MONEY.sub('以预算明细为准', activity.reason)
        activity.practical_tips = [MONEY.sub('以预算明细为准', tip) for tip in activity.practical_tips]
    for field in ('budget_advice', 'lodging_food', 'transport'):
        setattr(plan, field, [MONEY.sub('以预算明细为准', entry) for entry in getattr(plan, field)])
    plan.budget_advice = ['优先保留往返交通、住宿、基本餐饮和接驳。核对未计入的项目后，再决定可选开支。']
    return plan


def is_lodging(activity):
    return bool(re.search(r'入住|退房|住宿', activity.title) or
                (re.search(r'取.*行李|寄存.*行李|休息|休整|午休|睡觉|过夜', activity.title) and
                 re.search(r'酒店|宾馆|客栈|住宿|旅馆|民宿', activity.location)))


def is_visit(activity):
    return not activity.rail_segment_id and bool(re.search(r'游览|参观|景区|博物馆|公园|展馆|门票', activity.title))


def budget_rank(plan, report):
    """Compare independently checked candidates, favoring known prices over gaps."""
    failures = [issue['code'] for issue in report['issues'] if issue['status'] == 'fail']
    totals = summarize(plan.costs, plan.requirements)
    minutes = sum(route['minutes'] for route in plan.computation.get('routes', []))
    unpriced_essentials = sum(c.unit_cents is None and c.category != 'tickets' for c in plan.costs)
    lodging={quote_key(a.location) for a in plan.activities if is_lodging(a)}
    references=plan.budget_preflight.get('hotel_references',[])
    missing_reference=bool(lodging) and not any(quote_key(row['location']) in lodging and
        (row['lowest_price_cents'] is not None or row['cost_reference_cents'] is not None) for row in references)
    return (sum(code != 'BUDGET_EXCEEDED' for code in failures), len(failures),
            max(0, -report['remaining_cents']), unpriced_essentials, len(totals['unknown']), report['total_cents'], missing_reference, minutes)
