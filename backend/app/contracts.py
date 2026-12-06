import re
from datetime import date, datetime
from datetime import date as CalendarDate
from typing import Literal
from pydantic import BaseModel, Field, model_validator, field_validator

DOMAINS = ('traffic', 'hotel', 'weather', 'spots', 'food')
CAPABILITIES = (*DOMAINS, 'knowledge')
TaskCapability = Literal['traffic','hotel','weather','spots','food','knowledge','rental']

class DestinationLocation(BaseModel):
    input_name: str
    name: str
    province: str
    city: str
    district: str = ''
    kind: Literal['area', 'spot']
    station: str = ''
    source: str

    @property
    def region(self):
        return ' · '.join(dict.fromkeys(filter(None,(self.province,self.city,self.district))))

class Requirements(BaseModel):
    origin: str = Field(min_length=1)
    destination: str = Field(min_length=1)
    destination_location: DestinationLocation | None = None
    transport_mode: Literal['rail','driving'] = 'rail'
    rental_car: bool = False
    departure: date
    returning: date
    people: int = Field(ge=1, le=10)
    rooms: int = Field(ge=1, le=10)
    budget_cents: int = Field(gt=0, le=100000000)
    budget_policy: Literal['reference', 'strict'] = 'reference'
    preferences: list[str] = []
    hard_constraints: list[str] = []
    source_message_ids: list[str] = []
    version: int = Field(default=1, ge=1)
    confirmed: bool = False

    @property
    def weather_area(self):
        location=self.destination_location
        return (location.district or location.city) if location else self.destination

    @model_validator(mode='after')
    def check(self):
        if not self.origin.strip() or not self.destination.strip():
            raise ValueError('请提供出发地与目的地')
        if not 1 <= (self.returning-self.departure).days <= 13:
            raise ValueError('行程支持 2—14 天，返程必须晚于出发')
        return self

class Task(BaseModel):
    task_id: str = Field(pattern=r'^[a-zA-Z0-9_-]{1,200}$')
    capability: TaskCapability
    inputs: dict = {}
    dependencies: list[str] = []
    priority: int = 0
    estimated_duration_seconds: float | None = Field(default=None, ge=0, le=3600)
    requirement_version: int = 1
    dag_revision: int = 1
    publish_result: bool = True
    guards: list[dict] = Field(default_factory=list)
    platform_snapshot: dict | None = None

class Evidence(BaseModel):
    id: str
    source_type: Literal['real','estimate','simulated','unknown']
    provider: str
    queried_at: str
    applicable_dates: list[str] = []
    values: dict = {}
    missing: list[str] = []
    url: str | None = None

class Cost(BaseModel):
    id: str
    label: str
    unit_cents: int | None = Field(default=None, ge=0)
    quantity: int = Field(gt=0)
    basis: Literal['person','person_direction','room_night','person_day','total']
    reliability: Literal['real','estimate','simulated','unknown']
    evidence_ids: list[str] = []
    category: Literal['rail','lodging','food','local_transport','tickets','reserve','other'] = 'other'
    activity_ids: list[str] = []


class VisitWindow(BaseModel):
    opens: datetime
    closes: datetime
    evidence_ids: list[str] = []

    @model_validator(mode='after')
    def check(self):
        if self.opens.utcoffset() is None or self.closes.utcoffset() is None or self.closes <= self.opens:
            raise ValueError('开放时间必须包含时区，结束时间必须晚于开始时间')
        return self


class PlaceReference(BaseModel):
    name: str
    city: str
    point: str
    evidence_ids: list[str]

class Activity(BaseModel):
    id: str
    start: datetime
    end: datetime
    title: str
    reason: str
    transfer_minutes: int | None = Field(default=None, ge=0)
    buffer_minutes: int = Field(default=0, ge=0)
    evidence_ids: list[str] = []
    alternative: str = '疲劳或天气不佳时减少户外活动，费用需复查。'
    transportation: str = ''
    cost_notes: str = ''
    reservation: str = ''
    practical_tips: list[str] = []
    rail_segment_id: str | None = None
    driving_journey_id: str | None = None
    fixed_time: bool = False
    constraint_source: Literal['legacy','model','user','tool'] = 'legacy'
    time_label: str = ''
    includes_transfer: bool = False
    origin_location: str = ''
    destination_location: str = ''
    transfer_predecessor_id: str | None = None
    optional: bool = True
    location: str = ''
    city: str = ''
    travel_mode: Literal['walking','driving','transit'] = 'driving'
    transfer_reliability: Literal['real','estimate','unknown'] = 'unknown'
    weather_exposure: Literal['indoor','outdoor','transit','unknown'] = 'unknown'
    weather_precautions: list[str] = []
    min_duration_minutes: int | None = Field(default=None, ge=0, le=1440)
    visit_windows: list[VisitWindow] = []
    transfer_before_start: bool = False
    place_reference: PlaceReference | None = None

class DayGuide(BaseModel):
    date: CalendarDate
    theme: str
    overview: str
    cutbacks: list[str]
    rain_plan: list[str]
    practical_tips: list[str]

class WeatherOption(BaseModel):
    signal: str
    impact: str
    adjustment: str
    cost_impact: str

class AdviceBlock(BaseModel):
    title: str
    recommendation: str
    tradeoffs: str
    price_note: str
    evidence_ids: list[str] = []

class BookingStep(BaseModel):
    when: str
    action: str
    reason: str

class TransportLeg(BaseModel):
    label: str
    route: str
    mode: str
    timing: str
    fare_note: str
    transfer_note: str
    evidence_ids: list[str] = []

class RailSeat(BaseModel):
    name: str
    price_cents: int | None = Field(default=None, ge=0)
    availability: str

class RailSegment(BaseModel):
    id: str
    train_code: str
    from_station: str
    to_station: str
    departure: datetime
    arrival: datetime
    duration: str
    seats: list[RailSeat] = []
    suggested_seat: str | None = None

class RailJourney(BaseModel):
    id: str
    direction: Literal['outbound','return']
    segments: list[RailSegment]
    queried_at: str
    evidence_id: str
    recommended: bool = False
    transfer_note: str = ''
    availability_note: str = ''

class DrivingJourney(BaseModel):
    id: str
    direction: Literal['outbound','return']
    origin: str
    destination: str
    origin_point: str
    destination_point: str
    distance_meters: int = Field(ge=0)
    duration_seconds: int = Field(gt=0)
    tolls_cents: int | None = Field(default=None, ge=0)
    toll_distance_meters: int | None = Field(default=None, ge=0)
    polyline: str = ''
    queried_at: str
    evidence_id: str
    recommended: bool = True
    note: str = ''

class Plan(BaseModel):
    schedule_mode: Literal['detailed','flexible'] = 'detailed'
    version: int = Field(ge=1)
    requirement_version: int
    requirements: Requirements
    summary: str
    base: str
    activities: list[Activity]
    costs: list[Cost]
    transport: list[str]
    lodging_food: list[str]
    weather_strategy: str
    unknowns: list[str]
    checklist: list[str]
    transport_legs: list[TransportLeg] = []
    daily_guides: list[DayGuide] = []
    weather_options: list[WeatherOption] = []
    stay_guide: list[AdviceBlock] = []
    dining_guide: list[AdviceBlock] = []
    budget_advice: list[str] = []
    booking_timeline: list[BookingStep] = []
    packing_list: list[str] = []
    trip_tips: list[str] = []
    rail_journeys: list[RailJourney] = []
    rail_query_notes: list[str] = []
    driving_journeys: list[DrivingJourney] = []
    driving_query_notes: list[str] = []
    deferred_activities: list[Activity] = []
    candidate_activities: list[Activity] = []
    candidate_costs: list[Cost] = []
    computation: dict = {}
    budget_preflight: dict = {}
    time_skeleton: dict = {}

class ToolConfig(BaseModel):
    id: str = Field(pattern=r'^[a-zA-Z0-9_-]{1,60}$')
    name: str = Field(min_length=1, max_length=100)
    url: str
    credential_env: str = Field(default='', pattern=r'^[A-Z0-9_]*$')
    auth_mode: Literal['bearer','amap_key'] = 'bearer'
    capabilities: list[Literal['traffic','hotel','weather','spots','food']]
    enabled: bool = False
    allowed_tools: list[str] = []
    status: str = 'configured'
    discovered: list[dict] = []
    version: int = 1

    @model_validator(mode='after')
    def endpoint(self):
        from urllib.parse import urlparse
        u=urlparse(self.url)
        if u.scheme not in ('http','https') or not u.hostname or u.username or u.password or u.query:
            raise ValueError('请使用不含凭据及查询参数的 HTTP(S) Streamable MCP 地址')
        if u.hostname.lower() in ('169.254.169.254','100.100.100.200','metadata.google.internal','metadata.google.internal.'):
            raise ValueError('不允许连接云主机元数据地址')
        if self.auth_mode=='amap_key':
            if (u.scheme,u.hostname,u.path,u.port)!=('https','mcp.amap.com','/mcp',None):
                raise ValueError('高德 Key 仅允许发送至官方 https://mcp.amap.com/mcp')
            if not re.fullmatch(r'AMAP_[A-Z0-9_]+',self.credential_env):
                raise ValueError('高德官方服务只允许读取 AMAP_ 开头的环境变量')
        elif self.credential_env and not re.fullmatch(r'(?:MCP|TOOL)_[A-Z0-9_]+',self.credential_env):
            raise ValueError('自定义 MCP 凭据变量必须以 MCP_ 或 TOOL_ 开头，避免读取模型或地图密钥')
        return self


class WeatherQuery(BaseModel):
    city: str = Field(min_length=1, max_length=80)
    date: CalendarDate | None = None
    version: int = Field(default=1, ge=1)
    source_message_ids: list[str] = []

    @field_validator('date',mode='before')
    @classmethod
    def blank_date(cls,value):
        return None if isinstance(value,str) and not value.strip() else value

class QueryRequest(BaseModel):
    capability: Literal['traffic','hotel','weather','spots','food']
    question: str = Field(min_length=1, max_length=2000)


class ServiceQuery(BaseModel):
    requests: list[QueryRequest] = Field(min_length=1, max_length=8)
    version: int = Field(default=1, ge=1)
    source_message_ids: list[str] = []


class TrainQueryDraft(BaseModel):
    origin: str | None = Field(default=None,max_length=80)
    destination: str | None = Field(default=None,max_length=80)
    date: CalendarDate | None = None
    people: int = Field(default=1,ge=1,le=10)
    include_weather: bool = False

    @field_validator('origin','destination','date',mode='before')
    @classmethod
    def blanks(cls,value):
        return value.strip() or None if isinstance(value,str) else value


class RequirementsDraft(BaseModel):
    origin: str | None = None
    destination: str | None = None
    transport_mode: Literal['rail','driving'] | None = None
    rental_car: bool | None = None
    departure: CalendarDate | None = None
    returning: CalendarDate | None = None
    people: int | None = Field(default=None, ge=1, le=10)
    rooms: int | None = Field(default=None, ge=1, le=10)
    budget_cents: int | None = Field(default=None, gt=0, le=100000000)
    budget_policy: Literal['reference', 'strict'] | None = None
    preferences: list[str] | None = None
    hard_constraints: list[str] | None = None

    @field_validator('*', mode='before')
    @classmethod
    def blank_is_unknown(cls, value):
        if isinstance(value,str):
            value=value.strip()
            if value in ('','未知','待定','未确定'): return None
        return value

class UnderstandingItem(BaseModel):
    kind: Literal['explicit', 'inferred'] = 'explicit'
    topic: Literal['photo', 'pace', 'content', 'budget', 'time', 'other'] = 'other'
    basis: str = Field(default='', max_length=120)
    reading: str = Field(min_length=1, max_length=200)
    effect: str = Field(default='', max_length=240)
    confidence: Literal['high', 'medium', 'low'] = 'medium'


class RouteDecision(BaseModel):
    intent: Literal['chat','greeting','simple_query','trip_planning','trip_change','trip_resume','trip_question','conflict_question','cancel_planning','run_status_query','needs_clarification','out_of_scope']
    reply: str = ''
    planning_action: Literal['none','start','update','resume'] = 'none'
    planning_evidence: str = ''
    recall_fields: list[Literal['origin','destination','transport_mode','departure','returning','people','rooms','budget_cents','preferences','hard_constraints']] = []
    query: ServiceQuery | WeatherQuery | None = None
    query_clarification: str = ''
    query_form: TrainQueryDraft | None = None
    requirements: RequirementsDraft | None = None
    clear_fields: list[Literal['departure','returning','people','rooms','budget_cents']] = []
    remove_preferences: list[str] = []
    remove_constraints: list[str] = []
    requirement_evidence: dict[str, str] = {}
    trip_clarification: str = Field(default='', max_length=400)
    understanding: list[UnderstandingItem] = []

    @model_validator(mode='before')
    @classmethod
    def relevant_payloads(cls, value):
        if not isinstance(value,dict): return value
        value=dict(value)
        if value.get('intent') not in ('trip_planning','trip_change','trip_resume','needs_clarification'):
            value['requirements']=None
            value['clear_fields']=[]
            value['remove_preferences']=[]
            value['remove_constraints']=[]
            value['requirement_evidence']={}
            value['trip_clarification']=''
            value['planning_action']='none'
            value['planning_evidence']=''
            value['understanding']=[]
        if value.get('intent')!='simple_query': value['query']=None
        if value.get('intent')!='simple_query': value['query_form']=None
        if value.get('query_clarification') is None: value['query_clarification']=''
        if value.get('reply') is None: value['reply']=''
        return value
