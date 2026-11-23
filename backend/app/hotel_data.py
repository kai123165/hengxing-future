"""Read Amap hotel details without turning POI reference prices into dated quotes."""
import re
from decimal import Decimal, InvalidOperation

from .opening_hours import _records


def detail_ids(responses, limit=10):
    found={}
    for response in responses:
        if response.get('service')!='amap-official':continue
        for row in _records(response.get('result',{})):
            name,poi=row.get('name',''),row.get('id')
            if not isinstance(name,str) or not isinstance(poi,str):continue
            hotel=str(row.get('typecode','')).startswith('10') or bool(re.search('酒店|宾馆|旅馆|客栈|民宿',name))
            if not hotel:continue
            economy=bool(re.search('如家|汉庭|7天|七天|锦江之星|格林|经济|快捷|宾馆|旅馆',name))
            found.setdefault(poi,(not economy,len(found)))
    already={r.get('arguments',{}).get('id') for r in responses if r.get('tool')=='maps_search_detail'}
    return sorted((poi for poi in found if poi not in already),key=found.get)[:limit]


def cents(value):
    if not isinstance(value,(str,int,float)) or isinstance(value,bool):return None
    text=str(value).strip().removeprefix('¥').removeprefix('￥').removesuffix('元')
    try:
        amount=Decimal(text)
        if not amount.is_finite() or amount<=0 or amount>100000:return None
        return int(amount*100)
    except InvalidOperation:return None


def price_references(evidence):
    rows={}
    for item in evidence:
        source=item.model_dump(mode='json') if hasattr(item,'model_dump') else item
        if source.get('source_type')!='real':continue
        for response in source.get('values',{}).get('responses',[]):
            if response.get('service')!='amap-official':continue
            for row in _records(response.get('result',{})):
                name=row.get('name','')
                if not isinstance(name,str) or not (str(row.get('typecode','')).startswith('10') or
                        re.search('住宿|酒店|宾馆|旅馆|客栈|民宿',name+str(row.get('type','')))):
                    continue
                business=row.get('business',{})
                if not isinstance(business,dict):business={}
                lowest=row.get('lowest_price') or business.get('lowest_price')
                cost=row.get('cost') or business.get('cost')
                rows[name]={'location':name,'poi_id':row.get('id',''),'evidence_id':source['id'],
                    'lowest_price_cents':cents(lowest),'cost_reference_cents':cents(cost),
                    'rating':row.get('rating') or business.get('rating') or '',
                    'price_status':'reference_only' if cents(lowest) is not None or cents(cost) is not None else 'missing',
                    'note':'高德地点参考数据，不代表所选入住日期、房型及房间数量的可订报价。'}
    return list(rows.values())


def has_price(result):
    return any(cents(row.get('lowest_price')) is not None or cents(row.get('cost')) is not None or
               (isinstance(row.get('business'),dict) and
                (cents(row['business'].get('lowest_price')) is not None or cents(row['business'].get('cost')) is not None))
               for row in _records(result))
