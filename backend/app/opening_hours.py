"""Use only simple, source-backed opening windows; leave complex rules unresolved."""
from datetime import datetime, time, timedelta, timezone
import json
import re

from .contracts import VisitWindow

TZ = timezone(timedelta(hours=8))
RANGE = re.compile(r'(\d{1,2}):(\d{2})\s*[-—–~～至]\s*(\d{1,2}):(\d{2})')


def _records(value):
    if isinstance(value,dict):
        yield value
        for child in value.values():
            yield from _records(child)
    elif isinstance(value,list):
        for child in value:
            yield from _records(child)
    elif isinstance(value,str) and value.lstrip().startswith(('{','[')):
        try:
            parsed=json.loads(value)
        except ValueError:
            return
        yield from _records(parsed)


def _daily_ranges(text):
    if text in ('全天开放','24小时开放','全天','00:00-24:00'):
        return [(0,1440)]
    raw = re.sub(r'^(?:每天|每日|周一至周日|周一到周日|周一至周天|周一至周末)\s*[:：]?\s*','',str(text).strip())
    matches = list(RANGE.finditer(raw))
    # Weekdays, seasonal changes, holidays and last-admission times need a real
    # parser/source query; extracting the first clock time would change their meaning.
    residue = RANGE.sub('',raw)
    if not matches or re.sub(r'[\s,，;；、/]', '', residue):
        return []
    result = []
    for match in matches:
        h1,m1,h2,m2 = map(int,match.groups())
        if not (h1<24 and m1<60 and h2<=24 and m2<60 and (h2<24 or m2==0)):
            return []
        start,end = h1*60+m1,h2*60+m2
        if end<=start:
            end+=1440
        result.append((start,end))
    return result


def attach_windows(plan,evidence):
    """Replace model-written windows with exact normalized evidence or POI hours."""
    result = plan.model_copy(deep=True)
    sources = [e for e in evidence if e.source_type=='real']
    today = datetime.now(TZ).date()
    for a in result.activities:
        if a.rail_segment_id:
            continue
        windows = []
        for source in sources:
            # Trusted normalized tool outputs can provide dated windows directly.
            for row in source.values.get('visit_windows',[]):
                if not isinstance(row,dict) or row.get('location')!=a.location:
                    continue
                window = VisitWindow(opens=row['opens'],closes=row['closes'],evidence_ids=[source.id])
                windows.append(window)
            for row in _records(source.values):
                if not a.location or row.get('name')!=a.location:
                    continue
                business = row.get('business',{})
                if not isinstance(business,dict):
                    continue
                weekly = _daily_ranges(business.get('opentime_week',''))
                current = _daily_ranges(business.get('opentime_today',''))
                for index in range((plan.requirements.returning-plan.requirements.departure).days+1):
                    day = plan.requirements.departure+timedelta(days=index)
                    ranges = current if day==today and current else weekly
                    epoch = datetime.combine(day,time.min,TZ)
                    for left,right in ranges:
                        windows.append(VisitWindow(opens=epoch+timedelta(minutes=left),
                                                   closes=epoch+timedelta(minutes=right),evidence_ids=[source.id]))
        # Drop invented/unverified model windows instead of making them constraints.
        a.visit_windows = list({(w.opens,w.closes):w for w in windows}.values())
    return result
