"""Write detailed prose after the physical itinerary has passed validation."""
from pydantic import BaseModel, ConfigDict, Field, create_model
from .contracts import Plan

NARRATIVE_FIELDS=('summary','transport','lodging_food','weather_strategy','checklist','daily_guides',
                  'weather_options','stay_guide','dining_guide','budget_advice','booking_timeline','packing_list','trip_tips')
MINIMUMS={'stay_guide':2,'dining_guide':2,'budget_advice':3,'booking_timeline':4,'packing_list':6,'checklist':6,'trip_tips':3,'weather_options':3}
MINIMUMS['weather_strategy']=120


class ActivityNotes(BaseModel):
    model_config=ConfigDict(extra='forbid')
    id:str
    reason:str=Field(min_length=40)
    alternative:str
    practical_tips:list[str]=Field(min_length=2)


Narrative=create_model('RoadbookNarrative',__config__=ConfigDict(extra='forbid'),
    **{name:(Plan.model_fields[name].annotation,Field(...,min_length=MINIMUMS[name]) if name in MINIMUMS else ...)
       for name in NARRATIVE_FIELDS},activity_notes=(list[ActivityNotes],...))


def apply_narrative(plan,raw):
    prose=Narrative.model_validate(raw)
    notes={item.id:item for item in prose.activity_notes}
    if len(notes)!=len(prose.activity_notes) or set(notes)!={a.id for a in plan.activities}:
        raise ValueError('正文说明必须逐项覆盖已选活动，编号不得新增、重复或遗漏')
    dates=[guide.date for guide in prose.daily_guides]
    from datetime import timedelta
    expected=[plan.requirements.departure+timedelta(days=n) for n in range((plan.requirements.returning-plan.requirements.departure).days+1)]
    if sorted(dates)!=expected:raise ValueError('每日攻略必须完整覆盖确认日期，每日一项')
    result=plan.model_copy(deep=True)
    for name in NARRATIVE_FIELDS:setattr(result,name,getattr(prose,name))
    for activity in result.activities:
        note=notes[activity.id]
        activity.reason=note.reason;activity.alternative=note.alternative;activity.practical_tips=note.practical_tips
    return result


def narrative_sources(plan,evidence):
    """The writer cannot select transport: give it chosen transport plus all food/stay candidates."""
    selected={j.id for j in plan.rail_journeys if j.recommended}
    refs={ref for item in [*plan.activities,*plan.costs] for ref in item.evidence_ids}
    sources=[]
    for item in evidence:
        raw=item.model_dump(mode='json') if hasattr(item,'model_dump') else item
        values=raw.get('values',{})
        if 'railway' in values:
            journeys=[j for j in values['railway'].get('journeys',[]) if j['id'] in selected]
            if journeys:sources.append({**raw,'values':{'railway':{'journeys':journeys,'notes':values['railway'].get('notes',[])},'errors':values.get('errors',[])}})
        elif values.get('tool','').startswith('maps_direction_'):
            if raw['id'] in refs:sources.append(raw)
        else:sources.append(raw)
    return sources
