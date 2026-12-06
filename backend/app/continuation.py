"""Refresh a saved plan against new evidence and constrain unaffected time slots."""
from copy import deepcopy
from datetime import datetime


def compatible(old, new):
    defaults = {'origin': None, 'destination': None, 'transport_mode': 'rail', 'rental_car': False}
    return all(old.get(key, default) == new.get(key, default) for key, default in defaults.items())


def refresh_return(record, req, evidence):
    """Handle same-day, same-station timetable changes with current train facts."""
    if not record or req.transport_mode != 'rail':
        return None
    from .contracts import Plan
    from .planning_candidates import planning_view
    data = planning_view(Plan.model_validate(record['plan'])).model_dump(mode='json')
    old_req = data['requirements']
    if any(old_req.get(k) != req.model_dump(mode='json')[k] for k in ('departure', 'returning', 'people', 'rooms')):
        return None
    from .railway import evidence_rail, recommended_rail_cost
    journeys, notes = evidence_rail(evidence)
    old_selected = {j['direction']: j for j in data.get('rail_journeys', []) if j['recommended']}
    selected = {j.direction: j for j in journeys if j.recommended}
    if set(old_selected) != {'outbound', 'return'} or set(selected) != set(old_selected):
        return None
    mapping = {}
    for direction, old in old_selected.items():
        fresh = selected[direction]
        if len(old['segments']) != len(fresh.segments):
            return None
        for previous, current in zip(old['segments'], fresh.segments):
            if (previous['from_station'], previous['to_station']) != (current.from_station, current.to_station):
                return None
            if datetime.fromisoformat(previous['departure']).date() != current.departure.date():
                return None
            mapping[previous['id']] = current
    for activity in data['activities']:
        if activity.get('rail_segment_id'):
            segment = mapping.get(activity['rail_segment_id'])
            if segment is None:
                return None
            activity.update(rail_segment_id=segment.id, start=segment.departure.isoformat(),
                            end=segment.arrival.isoformat())
        activity['evidence_ids'] = []
    data.update(requirements=req.model_dump(mode='json'), requirement_version=req.version,
                rail_journeys=[j.model_dump(mode='json') for j in journeys], rail_query_notes=notes,
                computation={}, time_skeleton={})
    data['costs'] = [c for c in data['costs'] if c.get('category') != 'rail' and c['id'] != 'verified_rail_transport']
    cost = recommended_rail_cost(journeys, req.people)
    if cost:
        data['costs'].append(cost.model_dump(mode='json'))
    for item in data['costs']:
        available = {e['id'] if isinstance(e, dict) else e.id for e in evidence}
        item['evidence_ids'] = [ref for ref in item.get('evidence_ids', []) if ref in available]
        if not item['evidence_ids'] and item.get('reliability') == 'real':
            item['reliability'] = 'estimate'
    return data


def preserved_slots(record, candidate, req):
    if not record:
        return {}
    old = record['plan']
    new_req = req.model_dump(mode='json')
    old_req = {**old['requirements'], 'budget_policy': old['requirements'].get('budget_policy', 'reference')}
    ignored = {'version', 'confirmed', 'source_message_ids'}
    if {k: v for k, v in old_req.items() if k not in ignored} != {k: v for k, v in new_req.items() if k not in ignored}:
        return {}
    old_out = [j for j in old.get('rail_journeys', []) if j['recommended'] and j['direction'] == 'outbound']
    new_out = [j.model_dump(mode='json') for j in candidate.rail_journeys if j.recommended and j.direction == 'outbound']
    facts = lambda items: [(s['train_code'], s['from_station'], s['to_station'], s['departure'], s['arrival']) for j in items for s in j['segments']]
    if not old_out or facts(old_out) != facts(new_out):
        return {}
    old_back = [j for j in old.get('rail_journeys', []) if j['recommended'] and j['direction'] == 'return']
    new_back = [j.model_dump(mode='json') for j in candidate.rail_journeys if j.recommended and j.direction == 'return']
    if facts(old_back) == facts(new_back):
        return {}
    current = {a.id: a for a in candidate.activities}
    return {a['id']: (datetime.fromisoformat(a['start']), datetime.fromisoformat(a['end']))
            for a in old['activities'] if a['id'] in current and not a.get('rail_segment_id')
            and datetime.fromisoformat(a['end']).date() < req.returning
            and (current[a['id']].title, current[a['id']].location) == (a['title'], a['location'])}


def impact(record, plan):
    if not record:
        return None
    old = {a['id']: a for a in record['plan']['activities']}
    new = {a.id: a.model_dump(mode='json') for a in plan.activities}
    kept, changes = [], []
    fields = ('title', 'location', 'start', 'end', 'transfer_minutes', 'buffer_minutes')
    for key in sorted(old.keys() | new.keys()):
        before, after = old.get(key), new.get(key)
        if before and after and all(before.get(f) == after.get(f) for f in fields):
            kept.append(key)
        else:
            changes.append({'activity_id': key, 'before': {f: before.get(f) for f in fields} if before else None,
                            'after': {f: after.get(f) for f in fields} if after else None})
    return {'source_run_id': record['run_id'], 'source_plan_id': record['id'],
            'preserved_ids': kept, 'changed': changes}
