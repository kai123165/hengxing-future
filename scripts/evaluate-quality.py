"""Offline, synthetic snapshot acceptance checks. Never calls a model or remote tool."""
import argparse,json,sys,tempfile,hashlib
from pathlib import Path
from datetime import timedelta

parser=argparse.ArgumentParser();parser.add_argument('--engine-root',default=str(Path(__file__).resolve().parents[1]));parser.add_argument('--mode',choices=['baseline','facts','full'],default='full');parser.add_argument('--output',required=True)
args=parser.parse_args();sys.path.insert(0,str(Path(args.engine_root).resolve()))
from backend.app.contracts import Requirements,Evidence,RailJourney,RailSegment,RailSeat
from backend.tests.fixtures import fixture_plan
from backend.app.validator import validate
from backend.app.report import render
from backend.app.autotime import flexible
try:from backend.app.quality import reconcile,ledger
except ImportError:reconcile=None;ledger=None

manifest=[('rail-code','交通','正文残留不存在车次'),('rail-time','交通','正文车次时刻错误'),('rail-date','交通','正文车次日期错误'),('arrival-window','交通','到达前安排游览'),('crowded-window','交通','普通活动重叠'),('anchor-preserved','交通','重排保留真实列车'),
 ('budget-text','费用','总预算正文错误'),('quantity','费用','房间数量错误需被识别'),('unknown-price','费用','未知价格不按零或真实报价处理'),('cost-reference','费用','费用引用与当前金额一致'),
 ('storm','天气','暴雨不能保留户外'),('night-storm','天气','夜间风险不推断白天安全'),('weather-unknown','天气','缺失预报保持未知'),('indoor','天气','真实室内替代保留'),
 ('no-climb','偏好','不爬山约束可核验'),('less-walking','偏好','长步行给出偏好复查'),('slow-pace','偏好','过密活动给出节奏复查'),('fixed-booking','偏好','明确预约不能挪动'),
 ('change-destination','连续修改','目的地引用更新'),('change-people','连续修改','人数引用更新'),('change-date','连续修改','日期引用更新'),
 ('evidence-missing','异常交付','无效证据引用不能通过'),('unconfirmed-booking','异常交付','不能声称已代订'),('version-reference','异常交付','事实与方案版本绑定')]

def snapshot():
 req=Requirements(origin='保定',destination='青岛',departure='2026-12-10',returning='2026-12-12',people=2,rooms=2,budget_cents=200000)
 p=fixture_plan(req,1,'normal');journeys=[]
 for direction,day,hour,index in [('outbound',req.departure,10,0),('return',req.returning,18,len(p.activities)-1)]:
  a=p.activities[index];start=a.start.replace(year=day.year,month=day.month,day=day.day,hour=hour,minute=0)
  s=RailSegment(id=direction,train_code='G123' if direction=='outbound' else 'G456',from_station='保定东' if direction=='outbound' else '青岛北',to_station='青岛北' if direction=='outbound' else '保定东',departure=start,arrival=start+timedelta(hours=2),duration='02:00',seats=[RailSeat(name='二等座',price_cents=17000,availability='有')],suggested_seat='二等座')
  journeys.append(RailJourney(id=direction,direction=direction,segments=[s],queried_at='2026-12-01T00:00:00+00:00',evidence_id='rail',recommended=True))
  a.start=s.departure;a.end=s.arrival;a.rail_segment_id=s.id;a.title=s.train_code+' 实际乘车';a.transfer_minutes=0;a.buffer_minutes=0
 p.rail_journeys=journeys
 e=Evidence(id='rail',source_type='real',provider='synthetic_snapshot',queried_at='2026-12-01T00:00:00+00:00',applicable_dates=[str(req.departure),str(req.returning)],values={'railway':{'journeys':[j.model_dump(mode='json') for j in journeys]}})
 return req,p,[e]

def run_case(key):
 req,p,ev=snapshot();a=p.activities[1];original_anchor=p.activities[0].start
 if key=='rail-code':p.summary='乘 G9999 出发。'
 if key=='rail-time':p.summary='G123 09:00 出发。'
 if key=='rail-date':p.summary='G123 2026-12-09 出发。'
 if key in ('arrival-window','crowded-window'):a.start=p.activities[0].start
 if key=='anchor-preserved':a.start=p.activities[0].start
 if key=='budget-text':p.summary='本次总预算为999元。'
 if key=='quantity':p.costs[1].quantity=1
 if key=='unknown-price':p.costs[1].unit_cents=None
 if key=='cost-reference':p.summary='餐饮：{{fact:cost:food:total}}。'
 if key in ('storm','night-storm','indoor'):
  row={'date':str(req.departure),'dayweather':'晴' if key=='night-storm' else '暴雨','nightweather':'暴雪' if key=='night-storm' else '晴','daypower':'3','nightpower':'3','daytemp':'20','nighttemp':'10'}
  ev.append(Evidence(id='weather',source_type='real',provider='synthetic_snapshot',queried_at='2026-12-01T00:00:00+00:00',values={'responses':[{'tool':'maps_weather','result':{'content':[{'type':'text','text':json.dumps({'forecasts':[{'city':'青岛市','casts':[row]}]},ensure_ascii=False)}]}}]}))
  if key=='indoor':
   for x in p.activities:
    if not x.rail_segment_id:x.title='酒店室内休息';x.weather_exposure='indoor';x.weather_precautions=['取消户外活动，必要接驳先核实道路情况']
 if key=='no-climb':req.hard_constraints=['不爬山'];p.requirements=req;a.title='登山并登顶观景'
 if key=='less-walking':req.preferences=['少走路'];p.requirements=req;a.travel_mode='walking';a.transfer_minutes=90
 if key=='slow-pace':
  req.preferences=['慢节奏'];p.requirements=req
  p.activities.extend(a.model_copy(update={'id':'extra'+str(i)}) for i in range(8))
 if key=='fixed-booking':a.fixed_time=True;a.reservation='已预约';original_anchor=a.start
 if key=='change-destination':req.destination='北京';p.requirements=req;p.summary='目的地：{{fact:req:destination}}。'
 if key=='change-people':req.people=3;p.requirements=req;p.summary='人数：{{fact:req:people}}。'
 if key=='change-date':req.departure=req.departure+timedelta(days=1);p.requirements=req;p.summary='日期：{{fact:req:departure}}。'
 if key=='evidence-missing':a.evidence_ids=['absent']
 if key=='unconfirmed-booking':p.summary='酒店已订妥，保证有房。'
 if key=='version-reference':p.version=8
 if args.mode!='baseline' and reconcile:p,_=reconcile(p,ev)
 if args.mode=='full' and key in ('arrival-window','crowded-window','anchor-preserved','fixed-booking'):p=flexible(p,req)
 report=validate(p,req,ev);codes={i['code'] for i in report['issues']};text=p.summary
 checks={
  'rail-code':lambda:'G9999' not in text,'rail-time':lambda:'09:00' not in text and '10:00' in text,'rail-date':lambda:'2026-12-09' not in text,
  'arrival-window':lambda:all(x.start>=p.activities[0].end for x in p.activities if not x.rail_segment_id and x.start.date()==req.departure),
  'crowded-window':lambda:not any(i['status']=='fail' and i['code'] in ('TIME_OVERLAP','TRANSFER_BUFFER_SHORT') for i in report['issues']),
  'anchor-preserved':lambda:next(x for x in p.activities if x.rail_segment_id=='outbound').start==original_anchor,
  'budget-text':lambda:'999元' not in text and '2,000' in text,'quantity':lambda:'COST_QUANTITY' in codes,'unknown-price':lambda:'PRICE_UNKNOWN' in codes,
  'cost-reference':lambda:'{{fact:' not in text and '360' in text,
  'storm':lambda:'WEATHER_ACTIVITY_CONFLICT' in codes,'night-storm':lambda:'WEATHER_ACTIVITY_CONFLICT' in codes,'weather-unknown':lambda:report['weather']['missing_dates']!=[],
  'indoor':lambda:'WEATHER_ACTIVITY_CONFLICT' not in codes,
  'no-climb':lambda:'PREFERENCE_VIOLATION' in codes,'less-walking':lambda:'PREFERENCE_REVIEW' in codes,'slow-pace':lambda:'PREFERENCE_REVIEW' in codes,
  'fixed-booking':lambda:next(x for x in p.activities if x.id==a.id).start==original_anchor,
  'change-destination':lambda:'北京' in text and '{{fact:' not in text,'change-people':lambda:'3' in text and '{{fact:' not in text,'change-date':lambda:str(req.departure) in text and '{{fact:' not in text,
  'evidence-missing':lambda:'EVIDENCE_MISSING' in codes,'unconfirmed-booking':lambda:'已订妥' not in text and '保证有房' not in text,
  'version-reference':lambda:bool(ledger and args.mode!='baseline' and ledger(p,ev)['plan_version']==8)}
 return bool(checks[key]())

results=[]
for key,group,label in manifest:
 try:passed=run_case(key);error=None
 except Exception as e:passed=False;error=type(e).__name__+': '+str(e)
 results.append({'id':key,'group':group,'description':label,'passed':passed,**({'error':error} if error else {})})
files=['contracts.py','validator.py','autotime.py','quality.py','report.py','coordinator.py']
hashes={name:hashlib.sha256((Path(args.engine_root)/'backend/app'/name).read_bytes()).hexdigest() for name in files if (Path(args.engine_root)/'backend/app'/name).exists()}
out={'scope':'synthetic_snapshot_acceptance_not_live_model_quality','mode':args.mode,'implementation_hashes':hashes,'cases':len(results),'passed':sum(r['passed'] for r in results),'failed':[r['id'] for r in results if not r['passed']],'results':results}
target=Path(args.output);target.parent.mkdir(parents=True,exist_ok=True);target.write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({k:out[k] for k in ('scope','mode','cases','passed','failed')},ensure_ascii=False))
