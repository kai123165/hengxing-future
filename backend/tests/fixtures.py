from datetime import timedelta
from backend.app.contracts import Plan

def fixture_plan(req, version, scenario):
    days=(req.returning-req.departure).days+1
    costs=[dict(id='rail',label='往返铁路',unit_cents=17000,quantity=req.people*2,basis='person_direction'),dict(id='hotel',label='独立客房',unit_cents=28000 if scenario=='conflict' else 16000,quantity=req.rooms*(days-1),basis='room_night'),dict(id='food',label='餐饮',unit_cents=6000,quantity=req.people*days,basis='person_day'),dict(id='local',label='市内交通',unit_cents=12000,quantity=1,basis='total'),dict(id='tickets',label='门票',unit_cents=8000,quantity=1,basis='total'),dict(id='reserve',label='必要预留',unit_cents=12000,quantity=1,basis='total')]
    for c in costs: c.update(reliability='simulated',evidence_ids=[])
    activities=[]
    for i in range(days):
        d=str(req.departure+timedelta(days=i))
        for j,(start,end,title) in enumerate([('09:00','11:00','铁路往返与接驳（班次待核实）' if i in (0,days-1) else '老城慢行'),('13:00','15:00','海岸公共区域散步'),('17:00','18:00','顺路用餐与休息')]):
            activities.append(dict(id=f'd{i}-{j}',start=d+'T'+start+':00+08:00',end=d+'T'+end+':00+08:00',title=('返程铁路与接驳（班次待核实）' if i==days-1 and j==2 else '上午区域慢行' if i==days-1 and j==0 else title),reason='显式样例：每天集中一个区域，减少折返；实际班次、路线与费用须重新查询。',transfer_minutes=30,buffer_minutes=20,evidence_ids=[],alternative='下雨或疲劳时取消海岸散步，先回住处休息；额外费用待核实。'))
    return Plan(version=version,requirement_version=req.version,requirements=req,summary='显式模拟路书：保留人数、房间与日期，按老城和海岸区域安排轻松节奏。',base='青岛市南区候选区域，酒店与房态未核实',activities=activities,costs=costs,transport=['铁路班次、换乘与余票未知；请按实际查询结果重排首末日。','市内交通样例为预算预留，非高德实测。'],lodging_food=['酒店房费为模拟，每间每晚计算；未确认可订。','餐饮样例不代表具体商家营业与菜单。'],weather_strategy='无真实天气预报。大风或下雨时缩短海岸活动；室内备选费用待确认。',unknowns=['全部价格与活动仅供测试；真实铁路、天气、房态、门票和营业时间未知。'],checklist=[f'{req.departure} 出发前复查铁路、天气、住宿与预约。','确认独立客房数量、退改规则及所有未知费用。'])

