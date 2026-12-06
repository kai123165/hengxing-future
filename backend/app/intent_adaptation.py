"""Deterministic intent normalization and prompt-adaptation trace.

The model router decides the turn; this module records what the deterministic
adapter did with that decision and exposes the same rules to an offline
evaluation. It never calls the model or an external service.
"""
import re
from types import SimpleNamespace

from .intake import inferred_preferences, merge_inferred, province_recommendation
from .itinerary_policy import trip_pace, visit_targets


TRIP_INTENTS = ('trip_planning', 'trip_change', 'trip_resume')
PERSONAS = (
    (r'大学生|学生党|学生|毕业旅行', dict(topic='budget', confidence='medium',
        reading='可能更看重性价比，体力也比较好',
        effect='住宿和交通优先性价比，行程可以排得稍紧凑')),
    (r'情侣|闺蜜', dict(topic='photo', confidence='low',
        reading='可能在意的是一起玩的氛围和好看的照片',
        effect='优先有氛围感的街区、夜景和出片机位')),
    (r'带娃|亲子|小孩|孩子', dict(topic='pace', confidence='medium',
        reading='可能需要留出休息和机动时间',
        effect='每天留一段自由活动，避免排得过满')),
    (r'(?:[2-4２-４]|两|三|四)天|周末', dict(topic='time', confidence='medium',
        reading='时间不算长，想尽量玩到精华，少把时间花在路上',
        effect='每天 1 个主景点 + 1–2 个顺路点，减少折返')),
)


def _item(kind, topic, basis, reading, effect, confidence, *, applied, verified=None, source='rule'):
    return dict(kind=kind, topic=topic, basis=basis, reading=reading, effect=effect,
                confidence=confidence, applied=bool(applied),
                verified=bool(basis) if verified is None else bool(verified), source=source)


def desire_understanding(raw, applied, pace_value):
    """Turn explicit desire words into a reading that matches what the planner will do."""
    from .intake import intent_clauses
    clauses = [*applied, *intent_clauses(raw)]

    def find(pattern, deny=None):
        for clause in clauses:
            if re.search(pattern, clause) and not (deny and re.search(deny, clause)):
                return clause
        return ''

    photo_many = find(r'多拍|拍够|多留.{0,4}照片', r'不(?:想|要|喜欢|用|需要).{0,4}拍')
    photo = photo_many or find(r'拍照|出片|想拍|喜欢拍', r'不(?:想|要|喜欢|用|需要).{0,4}(?:拍照|出片)')
    relaxed = find(r'轻松|悠闲|慢游|宽松|佛系|不(?:要)?太?赶|别太赶|少折返',
                   r'不(?:想|要)?(?:轻松|悠闲)') if pace_value == 'relaxed' else ''
    rich = find(r'多安排|多去|多玩|多逛|尽量多|充实|紧凑|丰富') if pace_value == 'rich' else ''
    content = find(r'好看|好玩', r'不(?:想|要|喜欢).{0,4}(?:好看|好玩)')
    items = []
    if photo:
        packed = bool(photo_many) and pace_value != 'relaxed'
        items.append(_item('explicit', 'photo', photo,
            '想要好看、能出片的照片，不只是走马观花' if photo_many else '想拍好看的照片，重视出片',
            '每天多排 1–2 个出片景点，优先老城、夜景和网红机位，并留出拍照时段' if packed
            else '优先安排出片的地点和光线合适的时段，留出拍照时间',
            'high', applied=True))
    if relaxed:
        items.append(_item('explicit', 'pace', relaxed, '想放松一点，不想太赶',
            '每天少排景点、留出休息时间，少折返', 'high', applied=True))
    elif rich and not photo_many:
        items.append(_item('explicit', 'pace', rich, '想把行程排得充实一点，多看几个地方',
            '每天多排 1–2 个景点，减少空档和折返', 'high', applied=True))
    if content and not photo:
        items.append(_item('explicit', 'content', content, '想要好看、好玩、有内容的地方',
            '优先筛选有代表性的景点和街区，避免只排交通和休息', 'medium', applied=True))
    return items


def model_understanding(decision, raw, applied):
    """Keep the router's own explanation when its basis can be found in this turn."""
    items = []
    for item in (decision.understanding or []) if decision else []:
        data = item.model_dump() if hasattr(item, 'model_dump') else dict(item)
        basis = (data.get('basis') or '').strip()
        if basis and basis not in raw:
            continue
        if data['kind'] == 'explicit' and not basis:
            continue
        evidence = ' '.join(applied)
        visible = data['kind'] == 'explicit' and bool(basis) and (
            basis in evidence or any(value in data['reading'] for value in applied))
        items.append(_item(data['kind'], data['topic'], basis, data['reading'], data['effect'],
                           data['confidence'], applied=visible, verified=bool(basis) and basis in raw,
                           source='model'))
    return items


def persona_understanding(raw):
    """Identity words become explicit hypotheses, never silent planning changes."""
    items = []
    for pattern, spec in PERSONAS:
        match = re.search(pattern, raw)
        if match:
            items.append(_item('inferred', spec['topic'], match.group(0), spec['reading'],
                               spec['effect'], spec['confidence'], applied=False))
    return items


def understanding_items(raw, decision, applied, pace_value):
    items = desire_understanding(raw, applied, pace_value)
    covered = {item['topic'] for item in items}
    for item in (*model_understanding(decision, raw, applied), *persona_understanding(raw)):
        if item['topic'] in covered:
            continue
        items.append(item)
        covered.add(item['topic'])
    return items[:4]


def pace(preferences=None, hard_constraints=None):
    return trip_pace(SimpleNamespace(preferences=list(preferences or []), hard_constraints=list(hard_constraints or [])))


def destination_view(destination):
    if not destination:
        return dict(input=None, normalized=None, auto_recommended=False, note='')
    city, note = province_recommendation(destination)
    return dict(input=destination, normalized=city or destination, auto_recommended=bool(city), note=note)


def trace(text, decision):
    """Describe, without mutating the decision, what the adapter added this turn."""
    raw = (text or '').strip()
    intent = decision.intent if decision else 'chat'
    trip = intent in TRIP_INTENTS
    requirements = decision.requirements if decision else None
    before = list(requirements.preferences or []) if requirements else []
    adapted = merge_inferred(decision.model_copy(deep=True), raw) if trip else decision
    after = list(adapted.requirements.preferences or []) if adapted and adapted.requirements else []
    inferred = [item for item in after if item in inferred_preferences(raw)] if trip else []
    applied = [item for item in inferred if item not in before]
    evidence = (decision.planning_evidence or '').strip() if decision else ''
    destination = destination_view(requirements.destination if requirements else None)
    pace_value = pace(after, requirements.hard_constraints if requirements else None)
    understanding = understanding_items(raw, decision, applied, pace_value) if trip else []
    return dict(raw_text=raw, intent=intent, trip_intent=trip,
                planning_action=decision.planning_action if decision else 'none',
                evidence_verbatim=bool(evidence) and evidence in raw,
                inferred_preferences=inferred, applied_preferences=applied,
                preferences_before=before, preferences_after=after,
                destination=destination, pace=pace_value, understanding=understanding,
                pending_inferences=[item for item in understanding
                                    if item['kind'] == 'inferred' and not item['applied']],
                guard_ok=not trip or (bool(evidence) and evidence in raw),
                clarification=decision.trip_clarification if decision else '')


def requirement_notes(draft, decision, raw, destination, session):
    from .intake import FIELDS, LABELS
    evidence = decision.requirement_evidence if decision else {}
    previous = session.get('intent_requirement_quotes') or {}
    retained = {}

    def quote(key, value_key=None):
        value = evidence.get(key, '').strip()
        slot = f'{key}:{value_key}' if value_key is not None else key
        source = value if value and value in raw else (key if key in raw else previous.get(slot, ''))
        if source:
            retained[slot] = source
        return source

    notes = [
        dict(text=value, kind=kind, quote=quote(value))
        for field, kind in (('hard_constraints', 'hard'), ('preferences', 'preference'))
        for value in draft.get(field) or []
    ]
    for field in (*FIELDS, 'transport_mode'):
        if field in draft:
            source = quote(field, draft[field])
            value = draft[field]
            if field == 'budget_cents':
                value = f'{value / 100:g} 元'
            elif field == 'transport_mode':
                value = {'driving': '自驾', 'rail': '铁路'}[value]
            elif field == 'destination' and destination.get('auto_recommended'):
                value = destination['input']
            kind = 'hard' if field != 'budget_cents' or draft.get('budget_policy') == 'strict' else 'preference'
            notes.append(dict(text=f'{LABELS[field]} {value}', kind=kind, quote=source))
    if draft.get('rental_car') is not None:
        notes.append(dict(text='需要租车' if draft['rental_car'] else '无需租车', kind='hard', quote=quote('rental_car', draft['rental_car'])))
    if destination.get('auto_recommended'):
        notes.append(dict(text=destination['normalized'], kind='suggestion', quote=destination['input'] if destination['input'] in raw else ''))
    notes.extend(dict(text=LABELS[field], kind='missing', quote='') for field in FIELDS if draft.get(field) is None)
    session['intent_requirement_quotes'] = retained
    return notes


def _matches(labels, preferences):
    return [label for label in labels if any(label in value for value in preferences)]


def evaluate(cases):
    """Compare the adapter with a no-adapter arm over labeled, scripted router output."""
    from .contracts import RouteDecision
    rows = []
    for case in cases:
        scripted = RouteDecision.model_validate(case['router'])
        baseline_preferences = list(scripted.requirements.preferences or []) if scripted.requirements else []
        baseline_pace = pace(baseline_preferences, scripted.requirements.hard_constraints if scripted.requirements else None)
        baseline_destination = scripted.requirements.destination if scripted.requirements else None
        adapted = merge_inferred(scripted.model_copy(deep=True), case['text'])
        record = trace(case['text'], adapted)
        expected = case.get('expect', {})
        required = expected.get('preferences', [])
        destination = record['destination']['normalized']
        rows.append(dict(
            id=case['id'], text=case['text'], expect=expected,
            baseline=dict(intent=scripted.intent, preferences=baseline_preferences, pace=baseline_pace,
                          destination=baseline_destination, plans=scripted.intent in TRIP_INTENTS),
            adapted=dict(intent=adapted.intent, preferences=record['preferences_after'], pace=record['pace'],
                         destination=destination, plans=record['trip_intent'],
                         auto_recommended=record['destination']['auto_recommended'],
                         evidence_verbatim=record['evidence_verbatim']),
            preference_hits=_matches(required, record['preferences_after']),
            baseline_preference_hits=_matches(required, baseline_preferences),
            destination_ok=(destination == expected['destination']) if expected.get('destination') else None,
            pace_ok=record['pace'] == expected['pace'] if expected.get('pace') else None,
            baseline_pace_ok=baseline_pace == expected['pace'] if expected.get('pace') else None,
            negative_leak=bool(record['applied_preferences']) if not expected.get('plans', True) else False,
        ))
    def rate(values):
        values = [value for value in values if value is not None]
        return round(sum(values) / len(values), 3) if values else None
    trip_rows = [row for row in rows if row['expect'].get('plans', True)]
    negative_rows = [row for row in rows if not row['expect'].get('plans', True)]
    province_rows = [row for row in trip_rows if row['expect'].get('province') and row['expect'].get('destination')]
    required_total = sum(len(row['expect'].get('preferences', [])) for row in trip_rows)
    adapted_hits = sum(len(row['preference_hits']) for row in trip_rows)
    baseline_hits = sum(len(row['baseline_preference_hits']) for row in trip_rows)
    summary = dict(
        cases=len(rows), trip_cases=len(trip_rows), negative_cases=len(negative_rows),
        preference_recall=round(adapted_hits / required_total, 3) if required_total else None,
        baseline_preference_recall=round(baseline_hits / required_total, 3) if required_total else None,
        destination_accuracy=rate([row['destination_ok'] for row in trip_rows]),
        province_baseline_ready=round(sum(1 for row in province_rows
                                          if row['baseline']['destination'] == row['expect']['destination']) / len(province_rows), 3) if province_rows else None,
        pace_accuracy=rate([row['pace_ok'] for row in trip_rows]),
        baseline_pace_accuracy=rate([row['baseline_pace_ok'] for row in trip_rows]),
        negative_leaks=sum(1 for row in negative_rows if row['negative_leak']),
        guard_failures=sum(1 for row in trip_rows if not row['adapted']['evidence_verbatim']),
        province_cases=len(province_rows),
        province_normalized=sum(1 for row in province_rows if row['adapted']['auto_recommended'] and row['destination_ok']),
        target_visits_480=dict(
            baseline=round(sum(visit_targets(480, row['baseline']['pace'])[0] for row in trip_rows) / len(trip_rows), 3),
            adapted=round(sum(visit_targets(480, row['adapted']['pace'])[0] for row in trip_rows) / len(trip_rows), 3)),
    )
    summary['passed'] = bool(
        (summary['preference_recall'] or 0) >= 0.95 and (summary['destination_accuracy'] or 0) >= 0.95
        and (summary['pace_accuracy'] or 0) >= 0.95 and summary['negative_leaks'] == 0
        and summary['guard_failures'] == 0)
    return dict(mode='deterministic_adapter_offline', external_calls=0,
                baseline='same scripted router output with adapter disabled',
                summary=summary, rows=rows)
