"""Opt-in minimal live model and read-only AMAP smoke test; never prints credentials."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import re
import sys
from datetime import datetime, timezone
from time import perf_counter

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))

from dotenv import load_dotenv
load_dotenv(ROOT/'.env')


def configured(name):return bool(os.getenv(name))


def error_summary(exc):
    text=str(exc)
    for name in ('MODEL_API_KEY','AMAP_API_KEY','RAIL_TOKEN','SEARCH_TOKEN'):
        secret=os.getenv(name)
        if secret:text=text.replace(secret,'[REDACTED]')
    return re.sub(r'([?&]key=)[^&\s]+',r'\1[REDACTED]',text)[:200]


async def model_check():
    from backend.app.adapters import CloudModel
    if not all(configured(key) for key in ('MODEL_BASE_URL','MODEL_NAME','MODEL_API_KEY')):
        return dict(status='skipped',reason='model_not_configured')
    previous=os.environ.get('MODEL_MAX_TOKENS')
    os.environ['MODEL_MAX_TOKENS']='32'
    started=perf_counter()
    try:
        reply=await CloudModel().chat([{'role':'user','content':'只回复OK，不要解释。'}],{})
        return dict(status='passed' if reply.strip()=='OK' else 'unexpected_reply',elapsed_seconds=round(perf_counter()-started,3),reply=reply[:80])
    except Exception as exc:
        return dict(status='failed',elapsed_seconds=round(perf_counter()-started,3),error_type=type(exc).__name__,error_code=error_summary(exc))
    finally:
        if previous is None:os.environ.pop('MODEL_MAX_TOKENS',None)
        else:os.environ['MODEL_MAX_TOKENS']=previous


async def amap_check():
    from backend.app.adapters import check_tool_result,connect
    from backend.app.contracts import ToolConfig
    if not configured('AMAP_API_KEY'):
        return dict(status='skipped',reason='amap_not_configured')
    config=ToolConfig(id='live-smoke',name='Live read-only smoke',url='https://mcp.amap.com/mcp',
        credential_env='AMAP_API_KEY',auth_mode='amap_key',capabilities=['spots'],enabled=True,
        allowed_tools=['maps_geo'],status='connected').model_dump()
    started=perf_counter()
    try:
        async with connect(config) as session:
            result=await session.call_tool('maps_geo',arguments={'address':'青岛市','city':'青岛'})
            check_tool_result(result)
        text=' '.join(getattr(item,'text','') for item in result.content)
        parsed=json.loads(text)
        geocodes=parsed.get('geocodes') or parsed.get('results') or []
        passed=bool(geocodes) and bool(geocodes[0].get('location'))
        return dict(status='passed' if passed else 'unexpected_result',elapsed_seconds=round(perf_counter()-started,3),
            tool='maps_geo',response_shape=list(parsed)[:10],result_count=len(geocodes),has_location=bool(geocodes and geocodes[0].get('location')))
    except Exception as exc:
        return dict(status='failed',elapsed_seconds=round(perf_counter()-started,3),error_type=type(exc).__name__,error_code=error_summary(exc))


async def run(output,ignore_env_proxy):
    if ignore_env_proxy:
        for key in ('HTTP_PROXY','HTTPS_PROXY','ALL_PROXY','NO_PROXY','http_proxy','https_proxy','all_proxy','no_proxy'):os.environ.pop(key,None)
    if not configured('MODEL_API_KEY') and not configured('AMAP_API_KEY'):
        raise SystemExit('未配置 MODEL_API_KEY 或 AMAP_API_KEY；本次未发起外部调用。')
    result=dict(scope='live_read_only_smoke',checked_at=datetime.now(timezone.utc).isoformat(),
        credentials_printed=False,external_calls_attempted=True,ignored_environment_proxy=ignore_env_proxy,
        model=await model_check(),amap=await amap_check())
    result['passed']=all(result[name]['status'] in {'passed','skipped'} for name in ('model','amap'))
    output.parent.mkdir(parents=True,exist_ok=True)
    output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(result,ensure_ascii=False,indent=2))
    if not result['passed']:raise SystemExit(1)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live',action='store_true',help='明确允许一次模型调用和一次高德只读查询')
    parser.add_argument('--ignore-env-proxy',action='store_true',help='仅本次进程忽略 HTTP_PROXY 等环境变量；不修改系统设置')
    parser.add_argument('--output',type=Path,default=ROOT/'artifacts/finals/live-smoke.json')
    args=parser.parse_args()
    if not args.live:parser.error('这是可能消耗额度的真实调用测试；确认后请加 --live')
    asyncio.run(run(args.output,args.ignore_env_proxy))


if __name__=='__main__':main()
