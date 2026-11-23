"""Optional MCP facade; the application calls the same functions directly.

Run: python -m backend.app.planning_mcp [--http --port 12307]
"""
import argparse
import asyncio
from typing import Literal

from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, Field

from .contracts import Plan
from .planning_solver import TravelArc, calculate_budget as budget, solve_itinerary as solve


class RouteInput(BaseModel):
    from_id: str
    to_id: str
    minutes: int = Field(ge=0, le=20160)
    reliability: Literal['real','estimate'] = 'estimate'
    evidence_ids: list[str] = []
    mode: Literal['walking','driving','transit'] = 'driving'
    origin: str = ''
    destination: str = ''


server = FastMCP('travel-planning', host='127.0.0.1', port=12307)


@server.tool()
async def solve_itinerary(plan: dict, routes: list[RouteInput], time_limit_seconds: float = 2.0) -> dict:
    """求解活动顺序、开放时间、车次接驳和预算。缺失路线不可视为0，UNKNOWN不等于无解。

    plan是项目Plan结构，routes必须对应具体活动及方向，提供者负责事实来源。
    返回完整Plan及computation计算记录。此工具不查询外部资源、不训练模型。
    """
    source = Plan.model_validate(plan)
    if not 0 < time_limit_seconds <= 10:
        raise ValueError('求解时限必须大于0且不超过10秒')
    arcs = [TravelArc(**row.model_dump()) for row in routes]
    result = await asyncio.to_thread(solve, source, source.requirements, arcs, time_limit=time_limit_seconds)
    return result.model_dump(mode='json')


@server.tool()
def calculate_budget(plan: dict) -> dict:
    """按人数、房间、晚数重新计算费用。未知单价保留null，并单列未知项目。"""
    source = Plan.model_validate(plan)
    return budget(source, source.requirements)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--http', action='store_true')
    parser.add_argument('--port', type=int, default=12307)
    options = parser.parse_args()
    server.settings.port = options.port
    server.run(transport='streamable-http' if options.http else 'stdio')
