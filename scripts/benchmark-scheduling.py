"""Deterministic local scheduler stress benchmark; no external calls.

Sessions in each batch share one Registry/AgentPool, so concurrency exercises the
real cross-session queue, capacity limits and fairness rules. Formal defaults use
the original fixed executor delays and the production one-second retry wait.
"""
import argparse
import asyncio
from contextlib import asynccontextmanager
import csv
import hashlib
import json
import math
from pathlib import Path
import statistics
import sys
import time
import traceback
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.app.agent_pool import AgentPool
from backend.app.contracts import DOMAINS, Requirements, Task
from backend.app.errors import ExecutionError
from backend.app.platform import AgentSpec, RuntimeSettings
from backend.app.scheduler import Registry, Scheduler
import backend.app.scheduler as scheduler_module

TOOLS = [dict(id='fixture', name='Fixed benchmark tool', url='http://127.0.0.1/mcp',
              capabilities=list(DOMAINS), enabled=True, allowed_tools=['fixture_query'],
              status='connected', discovered=[dict(name='fixture_query', inputSchema={'type': 'object'})], version=1)]
LATENCY = {('traffic-bad', 'traffic'): .02, ('traffic-good', 'traffic'): .08,
           ('weather', 'weather'): .05, ('hotel', 'hotel'): .12, ('spots', 'spots'): .18,
           ('food', 'food'): .10, ('weather-final', 'weather'): .05,
           ('all-in-one', 'traffic'): .08, ('all-in-one', 'weather'): .05,
           ('all-in-one', 'hotel'): .12, ('all-in-one', 'spots'): .18, ('all-in-one', 'food'): .10}
REQ = Requirements(origin='保定', destination='青岛', departure='2030-01-01', returning='2030-01-03',
                   people=2, rooms=1, budget_cents=300000)
MODES = ('serial', 'single-agent', 'static-multi', 'dynamic-multi')
LIMITATIONS = [
    'scope=simulation：仅验证本地 Scheduler/AgentPool 调度行为，不代表真实模型、MCP、网络或生产 SLA。',
    '执行器为固定延迟；小于15ms时用本地线程 time.sleep 避免 Windows 事件循环约15ms计时量化，其余用 asyncio.sleep；不包含模型推理与 I/O 长尾。',
    '故障由 SHA-256(seed, session, task, attempt) 均匀映射到 [0,1)，session 仅由故障率和样本序号构成；跨 Agent、模式、并发使用公共随机数，与完成顺序无关；仍是模拟故障。',
    'traffic-bad 在 traffic 第一次尝试固定失败，作为失败切换和动态画像学习的对照，因此 fault-rate=0 不是零故障组。',
    '每个 mode/fault-rate/concurrency 组共享一个 Registry 和 AgentPool；同批会话竞争真实共享队列，动态组在正式样本前执行配置数量的短会话。',
    'P95/P99 使用最近秩；每组样本量仍有限，不能据此证明极端分位或生产稳定性。',
    '公平让出选择最久未服务的可执行会话；最大连续执行数在无其他可执行会话时可能超过上限，强制争用回归单独验证饥饿边界。',
    '暂停测试验证任务边界：已执行任务完成后释放 slot，后续任务在 gate 前等待；运行中任务不被强制抢占。',
    '权限场景覆盖禁用 Agent、越权工具和仅选已授权 Agent；API 身份认证与数据权限另由后端回归测试覆盖。',
    '墙钟、吞吐量和排队时间受 Windows 计时器精度与并行噪声影响；故障序列和任务分配输入可复现，耗时不保证逐位相同。',
    '正式矩阵使用生产一致的1秒重试等待；快速档可用 --retry-delay 0 缩短时间，但不能替代正式结果。',
]


def fault_uniform(seed, session, task_id, attempt):
    """Stable common random draw, independent of agent selection and order."""
    key = json.dumps([seed, session, task_id, attempt], ensure_ascii=False, separators=(',', ':'))
    return int.from_bytes(hashlib.sha256(key.encode('utf-8')).digest()[:8], 'big') / 2**64


class SchedulerAsyncioProxy:
    """Scale only Scheduler's hard-coded 1s retry wait inside this benchmark."""
    def __init__(self, retry_delay):
        self.retry_delay = retry_delay

    def __getattr__(self, name):
        return getattr(asyncio, name)

    def sleep(self, delay, *args, **kwargs):
        return asyncio.sleep(self.retry_delay if delay == 1 else delay, *args, **kwargs)


class FixedEngine:
    def __init__(self, seed=2030, fault_rate=0, retry_delay=1, latency_scale=1):
        self.seed = seed
        self.fault_rate = fault_rate
        self.latency_scale = latency_scale
        self.retry_delay = retry_delay
        self.faults = []
        self.faults_by_run = {}

    def faults_for(self, run_id):
        return list(self.faults_by_run.get(run_id, ()))

    async def execute(self, assignment, req, emit, run_id):
        agent = assignment['executor']
        capability = assignment['capability']
        delay = LATENCY.get((agent, capability), .08) * self.latency_scale
        # Windows asyncio timers quantize sub-15ms sleeps to ~15ms. Use a local
        # worker-thread timer for short simulated delays to avoid a 10-20x cost;
        # this is not an external call and still yields to the event loop.
        if delay < .015:
            await asyncio.to_thread(time.sleep, delay)
        else:
            await asyncio.sleep(delay)
        task_id = assignment['task_id']
        attempt = assignment['attempt']
        fixed = agent == 'traffic-bad' and capability == 'traffic' and attempt == 1
        random_fault = fault_uniform(self.seed, run_id, task_id, attempt) < self.fault_rate
        if fixed or random_fault:
            reason = 'fixed_traffic_bad_control' if fixed else 'hashed_fault'
            fault = dict(session=run_id, task_id=task_id, attempt=attempt,
                         agent_id=agent, reason=reason)
            self.faults.append(fault)
            self.faults_by_run.setdefault(run_id, []).append(fault)
            raise ExecutionError('MODEL_INVALID_JSON')
        return dict(id=f"{task_id}:{agent}", values={}, source_type='simulated',
                    provider='fixed-benchmark-executor')


class ObservedPool(AgentPool):
    """Script-only capacity observer; never changes scheduling decisions."""
    def __init__(self):
        super().__init__()
        self.capacity_violations = []
        self.peak_active = 0
        self.peak_per_agent = {}
        self.active_runs = {}
        self.observations = 0

    @asynccontextmanager
    async def reserve(self, task, configs, failed, emit, gate=None, scheduling=None):
        run_id = (scheduling or {}).get('run_id')
        async with super().reserve(task, configs, failed, emit, gate, scheduling) as reserved:
            self.observations += 1
            self.peak_active = max(self.peak_active, self.total)
            if run_id is not None:
                self.active_runs[run_id] = self.active_runs.get(run_id, 0) + 1
            status = self.status()
            issues = []
            settings = task.platform_snapshot['settings']
            if self.total > settings['global_concurrency']:
                issues.append('global')
            if run_id is not None and self.active_runs[run_id] > settings['run_concurrency']:
                issues.append(f'run:{run_id}')
            for agent in task.platform_snapshot['agents']:
                count = self.active.get(agent['id'], 0)
                self.peak_per_agent[agent['id']] = max(self.peak_per_agent.get(agent['id'], 0), count)
                if count > agent['capacity']:
                    issues.append(f"agent:{agent['id']}")
                if count < 0:
                    issues.append(f"negative:{agent['id']}")
            if issues:
                self.capacity_violations.append(dict(task_id=task.task_id, run_id=run_id, issues=issues,
                                                      active=self.total, active_runs=dict(self.active_runs),
                                                      per_agent=dict(self.active)))
            try:
                yield reserved
            finally:
                if run_id is not None:
                    self.active_runs[run_id] -= 1


def new_runtime(mode, engine):
    registry = Registry()
    registry.pool = ObservedPool()
    scheduler = Scheduler(engine, registry)
    scheduler.mode = mode
    return scheduler


def agents_for(mode):
    if mode in ('serial', 'single-agent'):
        capacity = 1 if mode == 'serial' else 5
        return [AgentSpec(id='all-in-one', name='固定单体执行者', capabilities=list(DOMAINS), capacity=capacity).model_dump()]
    return [AgentSpec(id='traffic-bad', name='交通执行者A', capabilities=['traffic'], priority=10).model_dump(),
            AgentSpec(id='traffic-good', name='交通执行者B', capabilities=['traffic'], capacity=2).model_dump(),
            AgentSpec(id='weather', name='天气执行者', capabilities=['weather']).model_dump(),
            AgentSpec(id='hotel', name='住宿执行者', capabilities=['hotel']).model_dump(),
            AgentSpec(id='spots', name='景点执行者', capabilities=['spots']).model_dump(),
            AgentSpec(id='food', name='餐饮执行者', capabilities=['food']).model_dump()]


def snapshot_for(mode):
    if mode == 'serial':
        settings = RuntimeSettings(global_concurrency=1, run_concurrency=1, scheduling_mode='static')
    elif mode == 'single-agent':
        settings = RuntimeSettings(global_concurrency=5, run_concurrency=5, scheduling_mode='static')
    else:
        settings = RuntimeSettings(global_concurrency=4, run_concurrency=4,
                                   scheduling_mode='static' if mode == 'static-multi' else 'dynamic')
    return dict(agents=[dict(version=1, **agent) for agent in agents_for(mode)], settings=settings.model_dump())


def tasks_for(mode, mix='long-short', sample=0):
    snap = snapshot_for(mode)
    if mix == 'warmup':
        return [Task(task_id='traffic', capability='traffic', priority=1, platform_snapshot=snap),
                Task(task_id='weather', capability='weather', priority=1, platform_snapshot=snap),
                Task(task_id='hotel', capability='hotel', dependencies=['traffic'], platform_snapshot=snap)]
    if mix == 'fixed' or (mix == 'long-short' and sample % 2 == 0):
        return [Task(task_id='traffic', capability='traffic', priority=1, platform_snapshot=snap),
                Task(task_id='hotel', capability='hotel', dependencies=['traffic'], platform_snapshot=snap),
                Task(task_id='weather', capability='weather', platform_snapshot=snap),
                Task(task_id='spots', capability='spots', dependencies=['weather'], platform_snapshot=snap),
                Task(task_id='food', capability='food', dependencies=['spots'], platform_snapshot=snap),
                Task(task_id='weather_final', capability='weather', dependencies=['food'], platform_snapshot=snap)]
    return [Task(task_id='weather', capability='weather', priority=2, platform_snapshot=snap),
            Task(task_id='food', capability='food', dependencies=['weather'], priority=1, platform_snapshot=snap)]


def nearest_rank(values, quantile):
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(quantile * len(ordered)) - 1)]


async def run_session(scheduler, run_id, timeout=30, mix='long-short', sample=0):
    """One measured/warmup session on the group's shared scheduler and pool."""
    engine = scheduler.engine
    gate = asyncio.Event()
    gate.set()
    waits = []
    counts = dict(failures=0, retries=0, switches=0, attempts=0, succeeded=0)
    events = []
    pool = scheduler.registry.pool
    max_run_streak = 0
    fairness_yields = 0

    def emit(*args, **kwargs):
        nonlocal max_run_streak, fairness_yields
        event_type = args[0]
        events.append(dict(event=event_type, **kwargs))
        if event_type == 'task.failed':
            counts['failures'] += 1
        elif event_type == 'task.retry_scheduled':
            counts['retries'] += 1
        elif event_type == 'task.assigned':
            counts['attempts'] += 1
        elif event_type == 'task.succeeded':
            counts['succeeded'] += 1
        elif event_type == 'agent.switched':
            counts['switches'] += 1
        elif event_type == 'scheduler.task_decision':
            scheduling = kwargs['scheduling']
            waits.append(scheduling['wait_seconds'])
            max_run_streak = max(max_run_streak, scheduling.get('run_streak', 0))
            fairness_yields += int(scheduling.get('fairness_yielded_by') is not None)

    started = perf_counter()
    tasks = tasks_for(scheduler.mode, mix, sample)
    success = False
    error = None
    timed_out = False
    terminal_fault_failure = False
    try:
        result = await asyncio.wait_for(
            scheduler.run(tasks, REQ, TOOLS, emit, run_id, gate, lambda: False, lambda *args: None), timeout)
        success = len(result) == len(tasks) and counts['succeeded'] == len(tasks)
    except asyncio.TimeoutError:
        timed_out = True
        error = 'SESSION_TIMEOUT'
    except asyncio.CancelledError:
        error = 'SESSION_CANCELLED'
    except BaseException as exc:
        error = traceback.format_exc()
        terminal_fault_failure = isinstance(exc, ExecutionError) and exc.code == 'MODEL_INVALID_JSON'
    faults = engine.faults_for(run_id)
    failed_keys = {(item['task_id'], item['attempt']) for item in faults}
    recovered = sum(1 for event in events if event['event'] == 'task.succeeded'
                    and (event.get('task_id'), event.get('attempt', 1) - 1) in failed_keys)
    violations = [item for item in pool.capacity_violations if item.get('run_id') == run_id]
    return dict(success=success, elapsed_seconds=perf_counter() - started, tasks=len(tasks),
                task_mix=mix, sample_parity='long' if len(tasks) == 6 else 'short',
                queue_wait_sum_seconds=sum(waits), max_queue_wait_seconds=max(waits, default=0),
                capacity_violations=len(violations), capacity_violation_details=violations,
                slot_leaks=0, shared_pool=True,
                deadlocks=int(bool(error) and 'DAG_BLOCKED' in str(error)),
                timeouts=int(timed_out), failed_tasks=len({e['task_id'] for e in events if e['event'] == 'task.failed'}),
                injected_faults=len(faults), recovered_faults=recovered,
                fault_recovery_rate=round(recovered / len(faults), 4) if faults else None,
                max_run_streak=max_run_streak, fairness_yields=fairness_yields,
                terminal_fault_failure=terminal_fault_failure,
                error=error, faults=faults, events=events, **counts)


async def benchmark_mode(mode, samples, concurrencies, warmup, fault_rates=(0,), seed=2030,
                         mix='long-short', session_timeout=30, retry_delay=1, latency_scale=1):
    rows = []
    summaries = []
    for fault_rate in fault_rates:
        for concurrency in concurrencies:
            engine = FixedEngine(seed, fault_rate, retry_delay, latency_scale)
            scheduler = new_runtime(mode, engine)
            pool = scheduler.registry.pool
            warmups = []
            for warm in range(warmup if mode == 'dynamic-multi' else 0):
                warm_row = await run_session(scheduler, f'warmup:{mode}:{fault_rate}:{concurrency}:{warm}',
                                             session_timeout, 'warmup', warm)
                warmups.append(dict(success=warm_row['success'], error=warm_row['error'],
                                    capacity_violations=warm_row['capacity_violations'],
                                    timeouts=warm_row['timeouts']))
            group = []
            measured_walls = []
            slot_leaks = 0
            slot_leak_details = []
            for begin in range(0, samples, concurrency):
                batch = []
                for index in range(begin, min(samples, begin + concurrency)):
                    batch.append(dict(mode=mode, concurrency=concurrency, fault_rate=fault_rate,
                                      sample=index + 1, session_id=f'session:{fault_rate}:{index}',
                                      seed=seed, group_warmup_sessions=warmup if mode == 'dynamic-multi' else 0,
                                      session_timeout_seconds=session_timeout))

                async def start(row):
                    started = perf_counter()
                    measured = await run_session(scheduler, row['session_id'], session_timeout, mix, row['sample'] - 1)
                    measured['_batch_seconds'] = perf_counter() - started
                    return measured

                metadata = batch
                measured_batch = await asyncio.gather(*(start(row) for row in metadata))
                measured_walls.append(max(row['_batch_seconds'] for row in measured_batch))
                for row, measured in zip(metadata, measured_batch):
                    measured.pop('_batch_seconds')
                    row.update(measured)
                group.extend(metadata)
                status = pool.status()
                leaked = int(status['active'] != 0 or status['waiting'] != 0 or any(status['per_agent'].values()))
                if leaked:
                    slot_leaks += 1
                    slot_leak_details.append(dict(batch_start=begin, pool_final=status))
            # Warmup cost is excluded; measured batches are sequential, so their walls add.
            wall = sum(measured_walls)
            elapsed = [row['elapsed_seconds'] for row in group]
            total_faults = sum(row['injected_faults'] for row in group)
            recovered = sum(row['recovered_faults'] for row in group)
            successful_tasks = sum(row['succeeded'] for row in group)
            planned_tasks = sum(row['tasks'] for row in group)
            summary = dict(mode=mode, concurrency=concurrency, fault_rate=fault_rate, task_mix=mix,
                           samples=len(group), success_rate=round(sum(row['success'] for row in group) / len(group), 4),
                           avg_elapsed_seconds=round(statistics.mean(elapsed), 4),
                           p50_elapsed_seconds=round(statistics.median(elapsed), 4),
                           p95_elapsed_seconds=round(nearest_rank(elapsed, .95), 4),
                           p99_elapsed_seconds=round(nearest_rank(elapsed, .99), 4),
                           max_queue_wait_seconds=round(max(row['max_queue_wait_seconds'] for row in group), 4),
                           max_session_seconds=round(max(elapsed), 4), wall_seconds=round(wall, 4),
                           throughput_tasks_per_second=round(successful_tasks / wall, 4),
                           planned_throughput_tasks_per_second=round(planned_tasks / wall, 4),
                           successful_tasks=successful_tasks, planned_tasks=planned_tasks,
                           avg_queue_wait_seconds=round(statistics.mean(row['queue_wait_sum_seconds'] for row in group), 4),
                           task_failures=sum(row['failures'] for row in group), failed_tasks=sum(row['failed_tasks'] for row in group),
                           retries=sum(row['retries'] for row in group), agent_switches=sum(row['switches'] for row in group),
                           injected_faults=total_faults, recovered_faults=recovered,
                           fault_recovery_rate=round(recovered / total_faults, 4) if total_faults else None,
                           capacity_violations=len(pool.capacity_violations),
                           slot_leaks=slot_leaks, slot_leak_details=slot_leak_details,
                           deadlocks=sum(row['deadlocks'] for row in group), timeouts=sum(row['timeouts'] for row in group),
                           session_errors=sum(row['error'] is not None for row in group),
                           terminal_fault_failures=sum(row['terminal_fault_failure'] for row in group),
                           unexpected_session_errors=sum(row['error'] is not None and not row['terminal_fault_failure'] for row in group),
                           peak_active=pool.peak_active, peak_per_agent=pool.peak_per_agent,
                           max_run_streak=max(row['max_run_streak'] for row in group),
                           fairness_yields=sum(row['fairness_yields'] for row in group),
                           group_warmup_sessions=len(warmups), warmup_results=warmups,
                           pool_final=pool.status())
            summaries.append(summary)
            rows.extend(group)
    return rows, summaries


class ControlledEngine:
    """Scenario executor: explicit enter/release events, optional first-attempt failure."""
    def __init__(self, fail_first=False):
        self.fail_first = fail_first
        self.entered = asyncio.Event()
        self.release = asyncio.Event()
        self.attempts = 0

    async def execute(self, assignment, *args):
        self.attempts += 1
        if self.fail_first and assignment['attempt'] == 1:
            raise ExecutionError('MODEL_INVALID_JSON')
        self.entered.set()
        await self.release.wait()
        return dict(id=assignment['task_id'], values={}, source_type='simulated', provider='scenario-executor')


async def scenario_pause_resume(mode, timeout):
    engine = ControlledEngine()
    scheduler = new_runtime(mode, engine)
    gate = asyncio.Event()
    gate.set()
    events = []
    first_done = asyncio.Event()

    def emit(*args, **kwargs):
        events.append(args[0])
        if args[0] == 'task.succeeded':
            # Clear synchronously at the completion boundary, before the scheduler
            # can make its next gate.wait()/dispatch decision.
            gate.clear()
            first_done.set()

    task = asyncio.create_task(scheduler.run(tasks_for(mode, 'fixed')[:2], REQ, TOOLS,
        emit, f'scenario:pause:{mode}', gate, lambda: False, lambda *a: None))
    checks = {}
    paused_status = None
    try:
        await asyncio.wait_for(engine.entered.wait(), timeout)
        gate.clear()
        engine.release.set()
        await asyncio.wait_for(first_done.wait(), timeout)

        async def wait_for_release():
            while True:
                status = scheduler.registry.pool.status()
                if status['active'] == 0:
                    return status
                await asyncio.sleep(0)

        paused_status = await asyncio.wait_for(wait_for_release(), timeout)
        checks['paused_slots_released'] = paused_status['active'] == 0
        checks['paused_not_waiting_on_pool'] = paused_status['waiting'] == 0
        checks['second_task_not_dispatched_while_paused'] = events.count('task.assigned') == 1
        gate.set()
        result = await asyncio.wait_for(task, timeout)
        checks['resume_completed'] = len(result) == 2
    finally:
        gate.set()
        engine.release.set()
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    status = scheduler.registry.pool.status()
    checks['clean_pool'] = status['active'] == status['waiting'] == 0
    return checks, dict(events=events, paused_pool=paused_status, pool_final=status)


async def scenario_cancel(mode, timeout):
    engine = ControlledEngine()
    scheduler = new_runtime(mode, engine)
    gate = asyncio.Event()
    gate.set()
    task = asyncio.create_task(scheduler.run(tasks_for(mode, 'fixed'), REQ, TOOLS,
        lambda *a, **kw: None, f'scenario:cancel:{mode}', gate, lambda: False, lambda *a: None))
    checks = {}
    try:
        await asyncio.wait_for(engine.entered.wait(), timeout)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        checks['cancelled'] = task.cancelled()
    finally:
        engine.release.set()
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    status = scheduler.registry.pool.status()
    checks['cancel_total_zero'] = status['active'] == 0
    checks['cancel_waiting_zero'] = status['waiting'] == 0
    checks['cancel_per_agent_zero'] = not any(status['per_agent'].values())
    return checks, dict(pool_final=status)


async def scenario_retry_or_switch(mode, name, timeout):
    engine = ControlledEngine(fail_first=True)
    scheduler = new_runtime(mode, engine)
    gate = asyncio.Event()
    gate.set()
    events = []
    # Warm up only dynamic profile, without consuming the controlled scenario engine.
    if mode == 'dynamic-multi':
        warm = new_runtime(mode, FixedEngine(seed=2030, latency_scale=.01))
        await run_session(warm, f'scenario:warm:{name}', timeout, 'fixed')
    engine.release.set()
    result = await asyncio.wait_for(scheduler.run(tasks_for(mode, 'fixed')[:1], REQ, TOOLS,
        lambda *a, **kw: events.append(dict(event=a[0], **kw)), f'scenario:{name}:{mode}', gate,
        lambda: False, lambda *a: None), timeout)
    status = scheduler.registry.pool.status()
    checks = {'completed': len(result) == 1, 'attempts_two': engine.attempts == 2,
              'retry_emitted': any(e['event'] == 'task.retry_scheduled' for e in events),
              'clean_pool': status['active'] == status['waiting'] == 0}
    if name == 'failure-switch':
        checks['switch_emitted'] = any(e['event'] == 'agent.switched' for e in events)
        assigned = [e.get('executor_agent_id') for e in events if e['event'] == 'task.assigned']
        checks['different_agents'] = len(assigned) == 2 and assigned[0] != assigned[1]
    return checks, dict(events=events, pool_final=status)


async def scenario_permission_boundary(mode, timeout):
    scheduler = new_runtime(mode, ControlledEngine())
    settings = RuntimeSettings(global_concurrency=1,
                               scheduling_mode='static' if mode == 'static-multi' else 'dynamic').model_dump()

    def snap(agents):
        return dict(agents=[dict(version=1, **agent) for agent in agents], settings=settings)

    disabled = AgentSpec(id='disabled', name='禁用执行者', capabilities=['weather'], enabled=False).model_dump()
    wrong_tool = AgentSpec(id='wrong-tool', name='越权执行者', capabilities=['weather'], tool_ids=['not-authorized']).model_dump()
    authorized = AgentSpec(id='authorized', name='已授权执行者', capabilities=['weather'], tool_ids=['fixture']).model_dump()

    async def select(agents):
        task = Task(task_id='permission', capability='weather', platform_snapshot=snap(agents))
        try:
            async with scheduler.registry.reserve(task, TOOLS, [], lambda *a, **kw: None):
                return 'selected'
        except ExecutionError as exc:
            return exc.code

    checks = {
        'disabled_agent_rejected': await asyncio.wait_for(select([disabled]), timeout) == 'AGENT_UNAVAILABLE',
        'unauthorized_tool_rejected': await asyncio.wait_for(select([wrong_tool]), timeout) == 'AGENT_UNAVAILABLE',
        'authorized_agent_selected': await asyncio.wait_for(select([disabled, wrong_tool, authorized]), timeout) == 'selected',
    }
    status = scheduler.registry.pool.status()
    checks['clean_pool'] = status['active'] == status['waiting'] == 0 and not any(status['per_agent'].values())
    return checks, dict(pool_final=status)


async def run_scenarios(timeout):
    rows = []
    for mode in ('static-multi', 'dynamic-multi'):
        for name in ('pause-resume', 'cancel', 'retry', 'failure-switch', 'permission-boundary'):
            started = perf_counter()
            error = None
            checks = {}
            evidence = {}
            try:
                if name == 'pause-resume':
                    checks, evidence = await asyncio.wait_for(scenario_pause_resume(mode, timeout), timeout)
                elif name == 'cancel':
                    checks, evidence = await asyncio.wait_for(scenario_cancel(mode, timeout), timeout)
                elif name == 'permission-boundary':
                    checks, evidence = await asyncio.wait_for(scenario_permission_boundary(mode, timeout), timeout)
                else:
                    checks, evidence = await asyncio.wait_for(scenario_retry_or_switch(mode, name, timeout), timeout)
            except BaseException:
                error = traceback.format_exc()
            rows.append(dict(scenario=name, mode=mode, level='real Scheduler.run + registry.reserve',
                             passed=bool(checks) and all(checks.values()) and error is None,
                             checks=checks, evidence=evidence, error=error,
                             elapsed_seconds=round(perf_counter() - started, 4)))
    return rows


def comparisons(summaries):
    result = []
    static = {(r['concurrency'], r['fault_rate']): r for r in summaries if r['mode'] == 'static-multi'}
    for dynamic in (r for r in summaries if r['mode'] == 'dynamic-multi'):
        base = static.get((dynamic['concurrency'], dynamic['fault_rate']))
        if base:
            result.append(dict(concurrency=dynamic['concurrency'], fault_rate=dynamic['fault_rate'],
                               static_success_rate=base['success_rate'], dynamic_success_rate=dynamic['success_rate'],
                               static_recovery_rate=base['fault_recovery_rate'], dynamic_recovery_rate=dynamic['fault_recovery_rate'],
                               static_p95_seconds=base['p95_elapsed_seconds'], dynamic_p95_seconds=dynamic['p95_elapsed_seconds']))
    return result


def acceptance(summaries, rows, scenarios):
    # Fault-injected terminal task failures are expected at finite max_attempts;
    # report reliability honestly without disguising it as a capacity/safety pass.
    permission_scenarios = [row for row in scenarios if row['scenario'] == 'permission-boundary']
    safety_checks = {
        'capacity_violations_zero': sum(r['capacity_violations'] for r in summaries) == 0,
        'deadlocks_zero': sum(r['deadlocks'] for r in summaries) == 0,
        'timeouts_zero': sum(r['timeouts'] for r in summaries) == 0,
        'slot_leaks_zero': sum(r['slot_leaks'] for r in summaries) == 0,
        'scenario_checks_all_pass': bool(scenarios) and all(r['passed'] for r in scenarios),
        'permissions_bypass_zero': len(permission_scenarios) == 2 and all(r['passed'] for r in permission_scenarios),
        'unexpected_session_errors_zero': sum(r['unexpected_session_errors'] for r in summaries) == 0,
        'nonfault_sessions_all_success': all(r['success'] for r in rows if r['fault_rate'] == 0),
    }
    return dict(**safety_checks, session_success_all=all(r['success'] for r in rows),
                permissions_bypass=dict(status='covered_by_agent_tool_boundary_scenario',
                passed=safety_checks['permissions_bypass_zero'],
                note='禁用 Agent、越权工具均被拒绝，混合配置只选已授权 Agent；API 身份认证与数据权限由后端回归测试覆盖。'),
                passed=all(safety_checks.values()),
                pass_rule='容量违规=0、死锁=0、超时=0、slot泄漏=0、场景检查全通过、Agent/工具权限绕过=0、非预期会话异常=0、0%随机故障组（多 Agent 模式仍含固定故障）全部成功。其他组单独报告会话成功率和故障恢复率。')


def write_summary(path, summaries, samples, concurrencies, warmup, result, scenarios):
    acc = result['acceptance']
    lines = ['# 调度压力基准结果', '',
             f"- 范围：`scope=simulation`；`external_calls=0`；seed=`{result['seed']}`。",
             f"- 样本：每组 {samples} 会话；并发 {concurrencies}；故障率 {result['fault_rates']}；任务集 `{result['task_mix']}`。",
             f'- 每个 mode/fault-rate/concurrency 组共享一个 Registry 和 AgentPool；同批会话竞争真实共享队列，动态组热身 {warmup} 个短会话。',
             f"- 固定延迟缩放 {result['latency_scale']}，脚本内代理将 Scheduler 硬编码1秒重试等待缩放为 {result['retry_delay_seconds']} 秒（正式档为1秒）；会话硬超时 {result['session_timeout_seconds']} 秒。",
             '- 故障：SHA-256(seed, session, task, attempt)，session 仅由故障率和样本序号构成；跨模式/并发使用公共随机数，`traffic-bad` 交通首尝固定失败。',
             '- P95/P99：最近秩。恢复率 = 故障尝试后同任务成功数 / 注入故障数，不等同于会话成功率。', '',
             '## 汇总', '',
             '| 模式 | 并发 | 故障率 | 成功率 | 平均秒 | P95秒 | P99秒 | 最大排队秒 | 最大会话秒 | 成功任务/秒 | 失败任务 | 重试 | 切换 | 恢复率 | 容量违规 | slot泄漏 | 死锁 | 超时 |',
             '| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |']
    for row in summaries:
        recovery = 'N/A' if row['fault_recovery_rate'] is None else f"{row['fault_recovery_rate']:.1%}"
        lines.append(f"| {row['mode']} | {row['concurrency']} | {row['fault_rate']:.0%} | {row['success_rate']:.1%} | "
                     f"{row['avg_elapsed_seconds']:.3f} | {row['p95_elapsed_seconds']:.3f} | {row['p99_elapsed_seconds']:.3f} | "
                     f"{row['max_queue_wait_seconds']:.3f} | {row['max_session_seconds']:.3f} | {row['throughput_tasks_per_second']:.3f} | "
                     f"{row['failed_tasks']} | {row['retries']} | {row['agent_switches']} | {recovery} | {row['capacity_violations']} | "
                     f"{row['slot_leaks']} | {row['deadlocks']} | {row['timeouts']} |")
    lines.extend(['', '## 动态 / 静态对比', '',
                  '| 并发 | 故障率 | 静态成功率 | 动态成功率 | 静态恢复率 | 动态恢复率 | 静态P95秒 | 动态P95秒 |',
                  '| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |'])
    for row in result['dynamic_static_comparison']:
        def rate(value):
            return 'N/A' if value is None else f'{value:.1%}'
        lines.append(f"| {row['concurrency']} | {row['fault_rate']:.0%} | {row['static_success_rate']:.1%} | "
                     f"{row['dynamic_success_rate']:.1%} | {rate(row['static_recovery_rate'])} | {rate(row['dynamic_recovery_rate'])} | "
                     f"{row['static_p95_seconds']:.3f} | {row['dynamic_p95_seconds']:.3f} |")
    lines.extend(['', '## 共享队列公平性', '',
                  '| 模式 | 公平让出次数 | 最大连续执行数 |', '| --- | ---: | ---: |'])
    for mode in ('serial', 'single-agent', 'static-multi', 'dynamic-multi'):
        mode_rows = [row for row in summaries if row['mode'] == mode]
        lines.append(f"| {mode} | {sum(row['fairness_yields'] for row in mode_rows)} | {max(row['max_run_streak'] for row in mode_rows)} |")
    lines.extend(['', '## 场景验收（真实 Scheduler.run）', '',
                  '| 场景 | 模式 | 结果 | 检查 |', '| --- | --- | --- | --- |'])
    for row in scenarios:
        detail = '; '.join(f'{key}={value}' for key, value in row['checks'].items()) or row['error'] or '无检查'
        lines.append(f"| {row['scenario']} | {row['mode']} | {'通过' if row['passed'] else '失败'} | {detail} |")
    lines.extend(['', '## 验收判定', '',
                  f"- 会话成功率：{sum(r['success'] for r in result['rows'])}/{len(result['rows'])}。0% 随机故障组必须全部成功，多 Agent 模式仍包含固定首试失败。其他组单列有限重试后的终态失败。",
                  f"- 判定规则：{acc['pass_rule']}", ''])
    labels = dict(capacity_violations_zero='容量违规 = 0', deadlocks_zero='死锁 = 0', timeouts_zero='超时 = 0',
                  slot_leaks_zero='slot 泄漏 = 0', scenario_checks_all_pass='暂停/取消/重试/切换检查通过',
                  permissions_bypass_zero='Agent/工具权限绕过 = 0',
                  unexpected_session_errors_zero='非预期会话异常 = 0',
                  nonfault_sessions_all_success='0% 随机故障组全部成功')
    for key, label in labels.items():
        lines.append(f"- [{'x' if acc[key] else ' '}] {label}：{'通过' if acc[key] else '失败'}")
    lines.append(f"\n**总判定：{'通过' if acc['passed'] else '失败'}**（会话成功率与故障恢复率单独报告，不混入安全判定）。")
    lines.extend(['', '## 口径与局限', '',
                  '- serial：单体、全局/运行并发 1；single-agent：单体、全局/运行并发 5。',
                  '- static-multi：专项多 Agent、全局/运行并发 4、静态优先级；dynamic-multi：相同容量，启用关键路径、老化、公平与近期表现。',
                  '- 每个 mode/fault-rate/concurrency 组共享 Registry/AgentPool；同批会话并发进入同一队列，批末检查容量是否全部归还。',
                  '- long-short：长短 DAG 按样本序号交替；fixed：全部为原六任务 DAG，作为对照组。',
                  '- 吞吐量 = 成功任务数 / 组墙钟；计划任务吞吐另存 planned_throughput_tasks_per_second；排队秒取任务决策事件 wait_seconds；失败任务按 task_id 去重，失败次数含可恢复尝试。',
                  '- 容量观测在每次 reserve 获取后检查 engine active 与 agent/global 限制；每组批末检查 total/active/waiting/per_agent。',
                  '- 公平让出次数来自 scheduler.task_decision.fairness_yielded_by；最大连续执行数来自同一事件的 run_streak。',
                  '- 暂停不抢占已执行任务：首个任务完成后必须释放 slot，后续任务在 gate 等待且不占池容量。', ''])
    lines.extend(f'- {item}' for item in LIMITATIONS)
    lines.append('')
    path.write_text('\n'.join(lines), encoding='utf-8')


async def run(args):
    rows = []
    summaries = []
    scenarios = await run_scenarios(args.scenario_timeout)
    original_asyncio = scheduler_module.asyncio
    scheduler_module.asyncio = SchedulerAsyncioProxy(args.retry_delay)
    try:
        for mode in MODES:
            mode_rows, mode_summaries = await benchmark_mode(
                mode, args.samples, args.concurrencies, args.warmup, args.fault_rates, args.seed,
                args.task_mix, args.session_timeout, args.retry_delay, args.latency_scale)
            rows.extend(mode_rows)
            summaries.extend(mode_summaries)
            print(json.dumps(dict(completed_mode=mode, sessions=len(rows)), ensure_ascii=False), flush=True)
    finally:
        scheduler_module.asyncio = original_asyncio
    config = dict(seed=args.seed, samples_per_group=args.samples, concurrency_levels=args.concurrencies,
                  fault_rates=args.fault_rates, warmup_sessions_per_dynamic_group=args.warmup,
                  task_mix=args.task_mix, long_short_mix=args.task_mix == 'long-short',
                  session_timeout_seconds=args.session_timeout, scenario_timeout_seconds=args.scenario_timeout,
                  retry_delay_seconds=args.retry_delay, latency_scale=args.latency_scale,
                  fault_algorithm='sha256(seed,session,task,attempt) -> first 64 bits / 2**64; common random numbers across agents/modes/concurrencies',
                  fault_session_key='session:{fault_rate}:{sample_index}; independent of mode, concurrency and agent',
                  fixed_control='traffic-bad/traffic fails attempt 1 in multi-agent modes',
                  registry_isolation='one shared Registry/ObservedPool per mode/fault-rate/concurrency group; sessions in each batch share the real queue',
                  warmup_scope='dynamic group warmups before measured batches; no cross-group profile sharing',
                  warmup_task_mix='traffic + weather + hotel(depends on traffic)',
                  percentile_method='nearest_rank', recovery_definition='faulted attempts followed by success on same task / injected faults',
                  delay_executor='local thread time.sleep below 15ms (Windows timer quantization avoidance); asyncio.sleep otherwise',
                  retry_wait_scope='script-only proxy scales Scheduler hard-coded 1s retry sleep; Scheduler.run logic unchanged; scenarios retain real 1s',
                  external_calls=0, scope='simulation')
    result = dict(config=config, seed=args.seed, scope='simulation', external_calls=0,
                  samples_per_group=args.samples, concurrency_levels=args.concurrencies,
                  fault_rates=args.fault_rates, warmup_sessions=args.warmup, task_mix=args.task_mix,
                  latency_scale=args.latency_scale, retry_delay_seconds=args.retry_delay,
                  session_timeout_seconds=args.session_timeout,
                  dynamic_static_comparison=comparisons(summaries), scenarios=scenarios,
                  rows=rows, summary=summaries, limitations=LIMITATIONS)
    result['acceptance'] = acceptance(summaries, rows, scenarios)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    with (args.output_dir / 'benchmark.csv').open('w', encoding='utf-8-sig', newline='') as handle:
        fields = sorted({key for row in rows for key in row})
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    (args.output_dir / 'benchmark-summary.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    scenario_doc = dict(scope='simulation', external_calls=0, seed=args.seed,
                        level='real Scheduler.run + Registry.reserve + AgentPool; no production code modified',
                        timeout_seconds=args.scenario_timeout, scenarios=scenarios,
                        all_passed=all(row['passed'] for row in scenarios),
                        pause_semantics='Gate waits at task/attempt boundaries; running work is not preempted.',
                        limitations=LIMITATIONS)
    (args.output_dir / 'stress-scenarios.json').write_text(json.dumps(scenario_doc, ensure_ascii=False, indent=2), encoding='utf-8')
    write_summary(args.output_dir / 'benchmark-summary.md', summaries, args.samples, args.concurrencies,
                  args.warmup, result, scenarios)
    print(json.dumps(dict(output_dir=str(args.output_dir), external_calls=0, groups=len(summaries),
                          samples=len(rows), scenarios=len(scenarios), acceptance=result['acceptance']), ensure_ascii=False))


def positive_int(value):
    parsed = int(value)
    if parsed < 1:
        raise argparse.ArgumentTypeError('必须为正数')
    return parsed


def nonnegative_int(value):
    parsed = int(value)
    if parsed < 0:
        raise argparse.ArgumentTypeError('不能为负数')
    return parsed


def probability(value):
    parsed = float(value)
    if not 0 <= parsed <= 1:
        raise argparse.ArgumentTypeError('故障率必须在 [0,1]')
    return parsed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--samples', type=positive_int, default=30)
    parser.add_argument('--concurrencies', type=positive_int, nargs='+', default=[1, 2, 4, 8, 16])
    parser.add_argument('--warmup', type=nonnegative_int, default=3)
    parser.add_argument('--fault-rates', type=probability, nargs='+', default=[0, .05, .20])
    parser.add_argument('--seed', type=int, default=2030)
    parser.add_argument('--fixed-mix', action='store_true', help='原六任务 DAG 对照组')
    parser.add_argument('--long-short-mix', action='store_true', help='长短混合（默认，保留显式参数兼容）')
    parser.add_argument('--session-timeout', type=float, default=30)
    parser.add_argument('--scenario-timeout', type=float, default=5)
    parser.add_argument('--retry-delay', type=float, default=1, help='模拟重试等待；默认 1 秒，与生产一致')
    parser.add_argument('--latency-scale', type=float, default=1, help='原固定延迟倍率；1 为原始延迟')
    parser.add_argument('--output-dir', type=Path, default=ROOT / 'artifacts/finals')
    args = parser.parse_args()
    args.task_mix = 'fixed' if args.fixed_mix else 'long-short'
    if args.session_timeout <= 0 or args.scenario_timeout <= 0 or args.retry_delay < 0 or args.latency_scale <= 0:
        parser.error('timeout/latency-scale 必须为正数，retry-delay 不能为负数')
    asyncio.run(run(args))


if __name__ == '__main__':
    main()
