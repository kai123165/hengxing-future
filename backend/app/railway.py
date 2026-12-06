"""Bounded, read-only round-trip queries; timetable facts never come from the model."""
import itertools
import json
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from .contracts import Evidence, RailJourney, RailSegment, RailSeat
from .store import now, uid
from .errors import ExecutionError, describe

CHINA = timezone(timedelta(hours=8))
RAIL_OPTIONS_PER_DIRECTION = 2


def rail_options(journeys):
    """The recommended journey and one alternative, retaining every segment."""
    field=lambda item,key:item[key] if isinstance(item,dict) else getattr(item,key)
    selected=[]
    for direction in ('outbound','return'):
        options=[item for item in journeys if field(item,'direction')==direction]
        options.sort(key=lambda item:not field(item,'recommended'))
        selected.extend(options[:RAIL_OPTIONS_PER_DIRECTION])
    return selected

def payload(result):
    structured = getattr(result, 'structuredContent', None)
    if isinstance(structured, list): return structured
    for part in result.content:
        if getattr(part, 'type', None) == 'text':
            if part.text.strip()=='很抱歉，未查到相关的列车余票。(没有查询到中转方案)':return []
            try:
                value = json.loads(part.text)
                if isinstance(value, list): return value
            except (ValueError, TypeError): pass
    return None

def stations(items, city):
    # City inventories include distant counties. Do not silently send a traveller
    # to a county station just because it belongs to the same prefecture.
    names = [r.get('station_name') for r in (items or []) if isinstance(r, dict)]
    local = [n for n in names if isinstance(n, str) and n.startswith(city)]
    return list(dict.fromkeys(local)) or [city]

def segment(row, id):
    required = ('start_train_code','from_station','to_station','start_date','start_time','arrive_date','arrive_time','lishi')
    if not isinstance(row, dict) or any(not row.get(k) for k in required): return None
    try:
        if not re.fullmatch(r'[A-Z]?\d{1,6}(?:/[A-Z]?\d{1,6})?', row['start_train_code']): return None
        departure = datetime.fromisoformat(row['start_date']+'T'+row['start_time']).replace(tzinfo=CHINA)
        arrival = datetime.fromisoformat(row['arrive_date']+'T'+row['arrive_time']).replace(tzinfo=CHINA)
        hours, minutes = map(int, row['lishi'].split(':'))
        if arrival <= departure or arrival-departure != timedelta(hours=hours, minutes=minutes): return None
        seats = []
        for seat in row.get('prices', []):
            price = None
            try:
                value = Decimal(str(seat.get('price')))
                if value.is_finite() and value >= 0: price = int(value*100)
            except (InvalidOperation, TypeError, ValueError): pass
            seats.append(RailSeat(name=str(seat.get('seat_name','待确认')),price_cents=price,availability=str(seat.get('num','待确认'))))
        return RailSegment(id=id,train_code=row['start_train_code'],from_station=row['from_station'],to_station=row['to_station'],departure=departure,arrival=arrival,duration=row['lishi'],seats=seats)
    except (ValueError, TypeError): return None

def seat_available(seat, people):
    value=seat.availability.strip()
    return seat.name != '无座' and (value in ('有','充足') or value.isdigit() and int(value)>=people)

def safe_journey(journey, people):
    if not all(any(seat_available(s, people) for s in leg.seats) for leg in journey.segments): return False
    for a,b in zip(journey.segments,journey.segments[1:]):
        minutes=(b.departure-a.arrival).total_seconds()/60
        # These are conservative planning margins, not station guarantees.
        if a.to_station!=b.from_station or minutes < 45: return False
    return True

def normalize(rows, direction, query_date, evidence_id, queried_at, offset=0):
    journeys=[]
    for i,row in enumerate(rows or []):
        if not isinstance(row,dict): continue
        jid=f'{evidence_id}-{direction}-{uid()[:12]}'
        raw_legs=row.get('ticketList') or [row]
        legs=[segment(leg,f'{jid}-{n+1}') for n,leg in enumerate(raw_legs)]
        if not legs or any(leg is None for leg in legs): continue
        if legs[0].departure.date().isoformat()!=query_date: continue
        if any(b.departure<=a.arrival for a,b in zip(legs,legs[1:])): continue
        transfers=[]
        for a,b in zip(legs,legs[1:]):
            wait=int((b.departure-a.arrival).total_seconds()/60)
            same=a.to_station==b.from_station
            transfers.append(f'{a.to_station}'+('站内换乘' if same else f' → {b.from_station}，需跨站')+f'，间隔 {wait} 分钟；'+('规划建议至少留45分钟' if same else '跨站规划建议至少留90分钟，实际交通耗时仍需核对'))
        journeys.append(RailJourney(id=jid,direction=direction,segments=legs,queried_at=queried_at,evidence_id=evidence_id,transfer_note='；'.join(transfers) or '直达，无需中转'))
    return journeys

def evidence_rail(evidence):
    journeys=[];notes=[]
    for item in evidence:
        values=item.values if isinstance(item,Evidence) else item.get('values',{})
        rail=values.get('railway',{})
        journeys.extend(RailJourney.model_validate(j) for j in rail.get('journeys',[]))
        notes.extend(rail.get('notes',[]))
    return journeys,list(dict.fromkeys(notes))

def raw_segment(s):
    return dict(start_train_code=s.train_code,from_station=s.from_station,to_station=s.to_station,start_date=s.departure.date().isoformat(),start_time=s.departure.strftime('%H:%M'),arrive_date=s.arrival.date().isoformat(),arrive_time=s.arrival.strftime('%H:%M'),lishi=s.duration,prices=[dict(seat_name=p.name,price=None if p.price_cents is None else str(Decimal(p.price_cents)/100),num=p.availability) for p in s.seats])

def usable_direct(journey, people, latest_arrival=None):
    return (len(journey.segments) == 1 and safe_journey(journey, people)
            and (latest_arrival is None or journey.segments[-1].arrival.date() <= latest_arrival))


def cheapest_seat(leg, people):
    available = [seat for seat in leg.seats if seat_available(seat, people)]
    return min(available, key=lambda seat: (seat.price_cents is None, seat.price_cents or 0), default=None)


def journey_fare(journey, people):
    seats = [cheapest_seat(leg, people) for leg in journey.segments]
    if any(seat is None or seat.price_cents is None for seat in seats):
        return None
    return sum(seat.price_cents for seat in seats) * people


def recommended_rail_cost(journeys, people):
    """The selected round trip can be totalled only when every leg is quoted."""
    from .contracts import Cost
    selected = [journey for journey in journeys if journey.recommended]
    if len(selected) != 2 or {journey.direction for journey in selected} != {'outbound', 'return'}:
        return None
    legs = [leg for journey in selected for leg in journey.segments]
    quotes = [next((seat for seat in leg.seats if seat.name == leg.suggested_seat and seat_available(seat, people)), None)
              for leg in legs]
    if any(seat is None or seat.price_cents is None for seat in quotes):
        return None
    return Cost(id='verified_rail_transport', label=f'往返铁路：建议席别，{len(legs)} 段 × {people} 人',
                category='rail', basis='total', quantity=1, unit_cents=sum(seat.price_cents for seat in quotes) * people,
                reliability='real', evidence_ids=list(dict.fromkeys(journey.evidence_id for journey in selected)))


def fare_order(journey, people):
    amount = journey_fare(journey, people)
    arrival = journey.segments[-1].arrival.timestamp()
    departure = journey.segments[0].departure.timestamp()
    return (amount is None, amount or 0, len(journey.segments),
            arrival if journey.direction == 'outbound' else -departure, arrival - departure)


async def query_direct_candidates(day, starts, ends, people, invoke, evidence_id, stamp,
                                  latest_arrival=None, filters=None):
    """Check station pairs until at least one feasible direct train is found."""
    found = []
    attempts = successful = 0
    for start, end in itertools.product(starts, ends):
        args = {**(filters or {}), 'date': day, 'fromStation': start,
                'toStation': end, 'format': 'json', 'limitedNum': 0}
        rows = await invoke('get-tickets', args)
        attempts += 1
        if rows is not None:
            successful += 1
            found.extend(j for j in normalize(rows, 'outbound', day, evidence_id, stamp)
                         if len(j.segments) == 1
                         and j.segments[0].from_station == start
                         and j.segments[0].to_station == end)
        if any(usable_direct(journey, people, latest_arrival) for journey in found):
            break
    return found, attempts, successful


async def query_round_trip(req, catalog, call, *, economy=False, rail_budget_cents=None):
    service='railway-12306'
    names={t['name'] for t in catalog if t['service']==service}
    if 'get-tickets' not in names: raise ExecutionError('NO_AUTHORIZED_TOOL','traffic')
    evid=uid();stamp=now();responses=[];errors=[];queries=[];notes=[];all_journeys=[]

    async def invoke(name,args):
        if name not in names: return None
        try:
            result=await call({'service':service,'name':name,'arguments':args})
            rows=payload(result)
            responses.append({'service':service,'tool':name,'arguments':args,'result':result.model_dump(mode='json')})
            if rows is None: raise ExecutionError('TOOL_RETURNED_ERROR','traffic')
            return rows
        except Exception as error:
            info=describe(error)
            errors.append({'tool':name,'code':info['code'],'arguments':args})
            return None

    origin=req.origin.strip().removesuffix('市')
    location=req.destination_location
    destination=(location.station or location.city) if location else req.destination
    destination=destination.strip().removesuffix('市')
    origins=stations(await invoke('get-stations-code-in-city',{'city':origin}),origin)
    destinations=[destination] if location and location.station else stations(await invoke('get-stations-code-in-city',{'city':destination}),destination)
    if location:
        notes.append(f'铁路查询以「{destination}」为到达或返程站点范围。实际目的地是「{location.name}」，需另核对车站与目的地之间的接驳。')
    direction_records=[]
    empty_transfers=set()
    connections={}
    direct_only=any(re.search(r'必须直达|只坐直达|仅限直达|不(?:接受|要)?(?:换乘|中转)',text) for text in req.hard_constraints)
    def eligible(journey):
        return (safe_journey(journey, req.people) and journey.segments[-1].arrival.date() <= req.returning
                and (not direct_only or len(journey.segments)==1))

    async def query_transfers(direction, day, pairs, found, *, economical=False,middle=''):
        if direct_only or 'get-interline-tickets' not in names:
            return 0, 0
        attempts=successful=0
        for start,end in pairs:
            query_key=(day,start,end,middle)
            if query_key in empty_transfers:continue
            args={'date':day,'fromStation':start,'toStation':end,'format':'json','limitedNum':10 if economical else 4,'sortFlag':'duration'}
            if middle:args['middleStation']=middle
            rows=await invoke('get-interline-tickets',args);attempts+=1
            if rows is not None:
                successful+=1
                found.extend(normalize(rows,direction,day,evid,stamp,len(found)))
                if not rows:empty_transfers.add(query_key)
            if not economical and any(len(j.segments)>1 and eligible(j) for j in found):break
        return attempts, successful

    async def query_connection(direction,day,start,hub,end):
        """Continue on the feeder's actual arrival date, including overnight trains."""
        key=(direction,day,start,hub,end)
        if key in connections:return connections[key],0,0
        attempts=successful=0
        rows=await invoke('get-tickets',{'date':day,'fromStation':start,'toStation':hub,'format':'json','limitedNum':0})
        attempts+=1;successful+=rows is not None
        feeders=[j.segments[0] for j in normalize(rows,direction,day,evid,stamp)
                 if len(j.segments)==1 and j.segments[0].from_station==start and j.segments[0].to_station==hub
                 and safe_journey(j,req.people) and j.segments[0].arrival.date()<=req.returning]
        dates=sorted({date for leg in feeders for date in (leg.arrival+timedelta(minutes=45),leg.arrival+timedelta(minutes=360))
                      if date.date()<=req.returning})
        onward={}
        for arrival_day in sorted({date.date().isoformat() for date in dates}):
            rows=await invoke('get-tickets',{'date':arrival_day,'fromStation':hub,'toStation':end,'format':'json','limitedNum':0})
            attempts+=1;successful+=rows is not None
            for journey in normalize(rows,direction,arrival_day,evid,stamp):
                if len(journey.segments)!=1 or not safe_journey(journey,req.people):continue
                leg=journey.segments[0]
                if leg.from_station==hub and leg.to_station==end:onward[leg.id]=leg
        found=[]
        for first,second in itertools.product(feeders,onward.values()):
            gap=(second.departure-first.arrival).total_seconds()/60
            if not 45<=gap<=360:continue
            found.extend(j for j in normalize([{'ticketList':[raw_segment(first),raw_segment(second)]}],direction,day,evid,stamp) if eligible(j))
        found.sort(key=lambda j:fare_order(j,req.people))
        connections[key]=found
        return found,attempts,successful

    for direction,day,starts,ends in [('outbound',str(req.departure),origins,destinations),('return',str(req.returning),destinations,origins)]:
        found=[];attempts=0;successful=0
        pairs=list(itertools.product(starts,ends))
        found, attempts, successful = await query_direct_candidates(
            day, starts, ends, req.people, invoke, evid, stamp, req.returning,
            {'sortFlag': 'startTime', 'sortReverse': direction == 'return'})
        for journey in found:
            journey.direction = direction
        # An empty main-station query is not evidence that the cities have no rail connection.
        if not any(len(j.segments)==1 and eligible(j) for j in found):
            extra_attempts, extra_successes = await query_transfers(direction, day, pairs, found)
            attempts += extra_attempts
            successful += extra_successes
        # The provider ranks short connections first. When its examples are too
        # tight, query an earlier feeder / later onward train at a known same-
        # station hub rather than inventing a train or accepting an unsafe gap.
        if not any(eligible(j) for j in found):
            hubs={}
            for j in found:
                if len(j.segments)==2:
                    a,b=j.segments
                    if a.to_station==b.from_station:hubs.setdefault(a.to_station,j)
            for anchor in list(hubs.values())[:2]:
                a,b=anchor.segments
                if direction=='outbound':
                    cutoff=b.departure-timedelta(minutes=45)-(a.arrival-a.departure)
                    # Upstream filters by integer hours, not minute precision.
                    args={'date':day,'fromStation':a.from_station,'toStation':a.to_station,'latestStartTime':cutoff.hour,'sortFlag':'startTime','sortReverse':True,'format':'json','limitedNum':6}
                else:
                    cutoff=a.arrival+timedelta(minutes=45)
                    if cutoff.date().isoformat()!=day:continue
                    args={'date':day,'fromStation':b.from_station,'toStation':b.to_station,'earliestStartTime':cutoff.hour+cutoff.minute/60,'sortFlag':'startTime','format':'json','limitedNum':6}
                original=a if direction=='outbound' else b
                if original.train_code.startswith(('G','D')):args['trainFilterFlags']='GD'
                rows=await invoke('get-tickets',args);attempts+=1
                if rows is not None:
                    successful+=1
                    for row in rows:
                        if row.get('from_station')!=original.from_station or row.get('to_station')!=original.to_station:continue
                        legs=[row,raw_segment(b)] if direction=='outbound' else [raw_segment(a),row]
                        combined=normalize([{'ticketList':legs}],direction,day,evid,stamp)
                        for j in combined:
                            if safe_journey(j,req.people):
                                j.transfer_note+='；由本次实际查询的相邻两段组合，需逐段核对与购票'
                                found.append(j)
                if any(safe_journey(j,req.people) for j in found):break
        direction_records.append(dict(direction=direction,day=day,pairs=pairs,found=found,attempts=attempts,successful=successful))

    if not direct_only:
        for record in direction_records:
            if any(eligible(j) for j in record['found']):continue
            anchors={}
            for other in direction_records:
                for journey in other['found']:
                    if len(journey.segments)!=2:continue
                    first,second=journey.segments
                    if first.to_station!=second.from_station:continue
                    route=(first.from_station,first.to_station,second.to_station)
                    if other['direction']!=record['direction']:route=tuple(reversed(route))
                    if (route[0],route[2]) in record['pairs']:anchors[route]=journey
            for start,hub,end in anchors:
                attempts,successful=await query_transfers(record['direction'],record['day'],[(start,end)],record['found'],middle=hub)
                record['attempts']+=attempts;record['successful']+=successful
                if not any(eligible(j) for j in record['found']):
                    joined,attempts,successful=await query_connection(record['direction'],record['day'],start,hub,end)
                    record['found'].extend(joined);record['attempts']+=attempts;record['successful']+=successful
                if any(eligible(j) for j in record['found']):
                    notes.append(f'{"去程" if record["direction"]=="outbound" else "返程"}依据已查铁路连接补查「{hub}」中转，逐段采用实际乘车日期；跨日到达不当作当天抵达。')
                    break

    def best_fare(record):
        prices = [journey_fare(j, req.people) for j in record['found'] if eligible(j)]
        return min((price for price in prices if price is not None), default=None)

    limit = req.budget_cents if rail_budget_cents is None else max(0, min(req.budget_cents, rail_budget_cents))

    def exceeds_budget():
        prices = [best_fare(record) for record in direction_records]
        return sum(price for price in prices if price is not None) > limit

    budget_search = economy or exceeds_budget()
    if budget_search:
        notes.append('为全程开支保留预算，补查其他同城直达及有足够余票、满足换乘余量的经济班次；比较实际席别价格，不默认升级商务座。')
        for record in direction_records:
            found=record['found'];direction=record['direction'];day=record['day']
            tried = {(r['arguments'].get('fromStation'),r['arguments'].get('toStation')) for r in [*responses,*errors]
                     if r['tool']=='get-tickets' and r['arguments'].get('date')==day and r['arguments'].get('limitedNum')==0}
            remaining_pairs = [pair for pair in record['pairs'] if pair not in tried]
            for start,end in remaining_pairs[:6]:
                extra, attempted, successful = await query_direct_candidates(day, [start], [end], req.people, invoke, evid, stamp, req.returning)
                for journey in extra:journey.direction=direction
                found.extend(extra)
                record['attempts']+=attempted
                record['successful']+=successful
        if exceeds_budget():
            for record in direction_records:
                # Revisit transfers even if the original result was already a
                # transfer: its first four short journeys can share one sold-out
                # onward train. Repeating that feeder cannot reduce its fare.
                attempts, successful = await query_transfers(record['direction'], record['day'], record['pairs'], record['found'], economical=True)
                record['attempts']+=attempts
                record['successful']+=successful
        for record in direction_records:
            if not economy and not exceeds_budget():break
            found=record['found']; day=record['day']; direction=record['direction']
            anchors={}
            for journey in found:
                if len(journey.segments)!=2:continue
                first,second=journey.segments
                if first.to_station==second.from_station:
                    anchors.setdefault((first.from_station,first.to_station,second.to_station),journey)
            for start,hub,end in list(anchors)[:2]:
                combinations,attempts,successful=await query_connection(direction,day,start,hub,end)
                record['attempts']+=attempts;record['successful']+=successful
                found.extend(combinations[:12])

    pools=[]
    for record in direction_records:
        unique={tuple((s.train_code,s.from_station,s.to_station,s.departure.isoformat()) for s in j.segments):j for j in record['found']}
        record['found']=list(unique.values())
        pools.append([j for j in record['found'] if eligible(j)])
    def pair_rank(pair):
        from .itinerary_policy import rail_pair_quality
        prices=[journey_fare(j,req.people) for j in pair]
        known=all(p is not None for p in prices)
        total=sum(p for p in prices if p is not None)
        transfers=sum(len(j.segments)-1 for j in pair)
        # Within the allowance preserve usable travel days before a small fare
        # saving, including economy searches. Beyond it compare actual fares.
        return (not known, total>limit if known else True,
                rail_pair_quality(pair,req) if known and total<=limit else (0,0,0),
                total if budget_search else transfers,
                transfers if budget_search else total,
                rail_pair_quality(pair,req),
                *(fare_order(j,req.people)[3:] for j in pair))
    def usable_visit_minutes(pair):
        from datetime import time
        start=pair[0].segments[-1].arrival+timedelta(minutes=60)
        end=pair[1].segments[0].departure-timedelta(minutes=60)
        total=0
        for i in range((req.returning-req.departure).days+1):
            day=req.departure+timedelta(days=i)
            left=max(start,datetime.combine(day,time(7),CHINA));right=min(end,datetime.combine(day,time(22),CHINA))
            total+=max(0,int((right-left).total_seconds()/60))
        return total
    selected=None;selected_rank=None;pair_count=0
    for pair in itertools.product(*pools):
        if pair[0].segments[-1].arrival>=pair[1].segments[0].departure:continue
        pair_count+=1;rank=pair_rank(pair)
        if selected_rank is None or rank<selected_rank:selected,selected_rank=pair,rank

    for record in direction_records:
        direction,day=record['direction'],record['day']
        attempts,successful=record['attempts'],record['successful']
        unique={tuple((s.train_code,s.from_station,s.to_station,s.departure.isoformat()) for s in j.segments):j for j in record['found']}
        found=list(unique.values())
        eligible_candidates=[j for j in found if eligible(j)]
        preferred=selected[0 if direction=='outbound' else 1] if selected else None
        if eligible_candidates:
            fewest=min(len(j.segments) for j in eligible_candidates)
            preferred_pool=[j for j in eligible_candidates if len(j.segments)==fewest]
            if preferred:
                preferred.recommended=True
                for leg in preferred.segments:
                    seat=cheapest_seat(leg,req.people)
                    leg.suggested_seat=seat.name if seat else None
        for j in found:
            j.availability_note='所列席别中有满足本次人数的坐席；以付款前库存为准' if all(any(seat_available(s,req.people) for s in leg.seats) for leg in j.segments) else '部分车段没有可确认满足本次人数的坐席，不作为可订承诺'
        found.sort(key=lambda j:(not j.recommended,not eligible(j),fare_order(j,req.people)))
        all_journeys.extend(found[:RAIL_OPTIONS_PER_DIRECTION])
        label='去程' if direction=='outbound' else '返程'
        scope=list(dict.fromkeys((r['arguments']['fromStation'],r['arguments']['toStation']) for r in [*responses,*errors] if r.get('arguments',{}).get('date')==day))
        queries.append({'direction':direction,'date':day,'station_pairs':scope,'attempts':attempts,'successful':successful,'candidates':len(found)})
        notes.append(f'{label} {day}：查询了 '+ '、'.join(f'{a}→{b}' for a,b in scope)+f'，完成 {successful}/{attempts} 次直达、中转或相邻区间查询。')
        if not found: notes.append(f'{label}未获得可核实的班次；空结果不等于当天无车，可能受预售范围、停运或查询覆盖影响。需在12306复查，不以其他日期班次替代。')
        elif not eligible_candidates: notes.append(f'{label}查到班次，但余票、换乘余量或日期未满足当前规划条件；只展示候选，不默认推荐可购买。')
        if eligible_candidates and fewest>1:notes.append(f'{label}在已查同城站点、日期及人数条件内未取得可用直达，才推荐中转；未完成的查询不代表没有直达。')
        if budget_search and preferred and fewest==1 and len(preferred.segments)>1:
            direct=min(preferred_pool,key=lambda j:fare_order(j,req.people))
            saving=journey_fare(direct,req.people)
            if saving is not None:
                saving-=journey_fare(preferred,req.people)
                notes.append(f'{label}所选中转比已查到的最低价直达共少 ¥{saving/100:,.2f}，已检查全员席位和站内换乘余量。')
    ticket_responses=[r for r in responses if r['tool'] in ('get-tickets','get-interline-tickets') and payload_dict(r['result']) is not None]
    if not ticket_responses:
        ticket_errors=[e for e in errors if e['tool'] in ('get-tickets','get-interline-tickets')]
        failures=[e for e in ticket_errors if e['code']!='RAIL_STATION_NOT_FOUND'] or ticket_errors
        if location and ticket_errors and all(e['code']=='RAIL_STATION_NOT_FOUND' for e in ticket_errors):
            notes.append('铁路服务未识别此地区的可用站点。本次未核实铁路方案，需要另行确认到达站和接驳，不视为当天无车。')
            return Evidence(id=evid,source_type='unknown',provider=service,queried_at=stamp,
                values={'railway':{'journeys':[],'queries':queries,'notes':notes},'errors':ticket_errors},missing=[notes[-1]])
        failure=failures[-1] if failures else {'code':'TOOL_RETURNED_ERROR','tool':None}
        raise ExecutionError(failure['code'],'traffic',tool=failure['tool'])
    notes.append('票价为查询时单人单程、对应席别的快照；不同席别不可混加。全员同席别余票、优惠资格及最终价格以12306付款前为准。')
    if errors: notes.append(f'有 {len(errors)} 项铁路查询未完成，已保留其他成功返回的班次；未完成部分不代表无车。')
    selected_cost=recommended_rail_cost(all_journeys,req.people)
    search={'economy':budget_search,'rail_budget_cents':limit,'selected_cents':selected_cost.unit_cents if selected_cost else None,
            'pair_candidates':pair_count,'scope':'queried_candidates','query_errors':len(errors),
            'usable_visit_minutes':usable_visit_minutes(selected) if selected else None}
    from .itinerary_policy import rail_visit_windows
    search['daytime_visit_minutes']=rail_visit_windows(selected,req) if selected else []
    notes.append('默认轻松游优先保留每日游览窗口，在交通预算内比较早到和下午/晚间返程；受实际班次或已确认时刻限制时需说明不足。')
    return Evidence(id=evid,source_type='real',provider=service,queried_at=stamp,applicable_dates=sorted({q['date'] for q in queries if q['successful']}),values={'responses':responses,'errors':errors,'railway':{'journeys':[j.model_dump(mode='json') for j in all_journeys],'queries':queries,'notes':notes,'budget_search':search}},missing=['余票和价格是查询快照，不代表已购票；市内接驳需按实际地址及路况核对。'],url='https://www.12306.cn/')

def payload_dict(result):
    if isinstance(result.get('structuredContent'), list):
        return result['structuredContent']
    for part in result.get('content',[]):
        try:
            value=json.loads(part.get('text',''))
            if isinstance(value,list):return value
        except (ValueError,TypeError):pass
    return None
