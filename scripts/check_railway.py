from pathlib import Path
Path('.qa').mkdir(exist_ok=True)
import asyncio, json, sys
from datetime import date, timedelta
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from backend.app.adapters import discover, connect

CONFIG=dict(id='railway-12306',name='12306 铁路查询（开源本地服务）',url='http://127.0.0.1:12305/mcp',credential_env='',capabilities=['traffic'],enabled=True,allowed_tools=[])
async def main():
    tools=await discover(CONFIG)
    print('tools:',[t['name'] for t in tools])
    Path('services/railway/tools.schema.json').write_text(json.dumps(tools,ensure_ascii=False,indent=2),encoding='utf-8')
    async with connect(CONFIG) as session:
        for name,args in [('get-current-date',{}),('get-station-code-of-citys',{'citys':'保定|青岛'})]:
            result=await session.call_tool(name,arguments=args)
            print(name,json.dumps(result.model_dump(mode='json'),ensure_ascii=False))
        current=await session.call_tool('get-current-date',arguments={})
        query_date=str(date.fromisoformat(current.content[0].text)+timedelta(days=1))
        result=await asyncio.wait_for(session.call_tool('get-tickets',arguments={'date':query_date,'fromStation':'保定','toStation':'青岛','format':'json','limitedNum':2}),55)
        record=result.model_dump(mode='json')
        Path('.qa/railway-query.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8')
        print('get-tickets:',json.dumps(record,ensure_ascii=False)[:4500])
asyncio.run(main())
