#!/usr/bin/env python
"""Bind each finals planning claim to a reproducible test or replay.

Usage:
    .venv/Scripts/python.exe scripts/verify-planning-acceptance.py --full-suite

Writes artifacts/finals/planning-acceptance.json and .md. No external calls are
made: the replay uses stored snapshots and synthetic same-city routes.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import platform
import re
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLAIMS = [
    dict(id='P1', title='全国省级目的地直接接受并自动推荐城市',
         requirement='用户给省级区域作目的地时，系统直接按代表性城市安排，不反复追问城市',
         tests=['backend/tests/test_core.py::test_every_province_level_destination_is_accepted_without_city_prompt']),
    dict(id='P2', title='用户偏好确定性地提高行程内容目标',
         requirement='“大学生/好看/好玩/多安排”等表述必须提高每日游览目标，而不是停留在默认节奏',
         tests=['backend/tests/test_itinerary_policy.py::test_student_fun_preferences_raise_the_daily_visit_target']),
    dict(id='P3', title='同名地点消歧，道路和地铁站不冒充景点',
         requirement='广场、公园等同名地点优先采用场馆 POI；无法唯一确定时保持未解析而不是猜坐标',
         tests=['backend/tests/test_plan_recovery.py::test_duplicate_landmark_names_prefer_the_venue_poi_over_road_and_metro',
                'backend/tests/test_plan_recovery.py::test_same_named_venues_with_different_details_stay_unresolved']),
    dict(id='P4', title='未解析地点不伪造接驳时间',
         requirement='地点不明确时清除旧的“实测”接驳，保留明确标注，不按城市中心或 0 分钟计算',
         tests=['backend/tests/test_plan_recovery.py::test_ambiguous_road_does_not_preserve_previous_wrong_real_transfer']),
    dict(id='P5', title='路线矩阵先解析端点再花查询预算，且预算内保住计划链',
         requirement='不可解析端点不占用路段预算；小预算截断时仍保留规划顺序的整条主链',
         tests=['backend/tests/test_plan_recovery.py::test_travel_matrix_drops_unresolved_endpoints_before_spending_the_pair_budget',
                'backend/tests/test_plan_recovery.py::test_travel_matrix_keeps_the_planned_chain_within_a_small_pair_budget']),
    dict(id='P6', title='地图限流退避重试而不是静默丢失路段',
         requirement='TOOL_RATE_LIMIT 等瞬时错误重试后恢复，仍失败才标记路段不可用',
         tests=['backend/tests/test_plan_recovery.py::test_route_query_retries_transient_rate_limit']),
    dict(id='P7', title='规划格式失败可诊断、可回退，且不误判为格式问题',
         requirement='非法补丁返回结构化字段诊断并触发重新规划；外部鉴权失败不以格式重试掩盖',
         tests=['backend/tests/test_plan_recovery.py::test_invalid_local_patch_falls_back_to_replan_and_keeps_real_diagnostic',
                'backend/tests/test_plan_recovery.py::test_format_failure_keeps_safe_diagnostics_for_recovery',
                'backend/tests/test_plan_recovery.py::test_external_model_auth_failure_is_not_retried_as_plan_format']),
    dict(id='P8', title='内容不足与写入失败时按真实状态降级交付',
         requirement='内容偏少进入修复；写入失败仍发布已验证行程并明确标注，不伪装成完整路书',
         tests=['backend/tests/test_itinerary_policy.py::test_content_failure_selects_a_repair_strategy_that_adds_visits_and_meals',
                'backend/tests/test_generation_runtime.py::test_writer_failure_publishes_validated_schedule_without_prose',
                'backend/tests/test_core.py::test_empty_return_date_is_partial_draft']),
    dict(id='P9', title='模糊出行表达被确定性归一为偏好、城市与内容目标',
         requirement='大学生/好玩/多安排等表述提高每日游览目标；省级目的地直接归一；闲聊不注入旅行偏好',
         tests=['backend/tests/test_intent_adaptation.py::test_labeled_fixture_evaluation_passes_without_external_calls',
                'backend/tests/test_intent_adaptation.py::test_chat_turns_do_not_inject_preferences',
                'backend/tests/test_intent_adaptation.py::test_province_destination_is_normalized_with_a_transparent_note']),
    dict(id='P10', title='重复失败自动进入案例冻结、对照与守卫式启用',
         requirement='重复确定性失败触发开发/留出案例；留出不足不提交模型任务；只有通过启用门槛才切换策略',
         tests=['backend/tests/test_evolution_auto.py::test_auto_start_freezes_development_and_holdout_cases_before_any_model_call',
                'backend/tests/test_evolution_auto.py::test_auto_start_blocks_promotion_evidence_without_two_holdout_signatures',
                'backend/tests/test_evolution_auto.py::test_auto_chain_evaluates_and_promotes_only_through_the_guard',
                'backend/tests/test_evolution_auto.py::test_auto_chain_records_a_rejection_and_keeps_the_base_policy']),
    dict(id='P11', title='本地知识检索作为调度任务进入规划证据链',
         requirement='默认工作流在规划前调度 knowledge；运行事件有分派与成功；证据 ID 进入规划上下文；未命中保持未知且不调用外部服务',
         tests=['backend/tests/test_knowledge_scheduling.py::test_scheduled_knowledge_task_persists_the_local_evidence',
                'backend/tests/test_knowledge_scheduling.py::test_planner_receives_knowledge_evidence_id_and_static_boundary',
                'backend/tests/test_knowledge_scheduling.py::test_seed_upgrades_only_the_untouched_five_domain_workflow',
                'backend/tests/test_knowledge_scheduling.py::test_local_knowledge_is_labeled_static_and_unmatched_cities_stay_unknown']),
]
REPLAY = 'scripts/replay-final-rail.py'


def run(cmd, timeout=900):
    started = datetime.now(timezone.utc)
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True,
                          encoding='utf-8', errors='replace', timeout=timeout,
                          env={**__import__('os').environ, 'PYTHONIOENCODING': 'utf-8'})
    elapsed = (datetime.now(timezone.utc) - started).total_seconds()
    return proc, elapsed


def counts(text):
    found = {}
    for word in ('passed', 'failed', 'error', 'skipped', 'xfailed', 'xpassed'):
        match = re.findall(rf'(\d+) {word}', text)
        if match:
            found[word] = int(match[-1])
    tail = [line for line in text.strip().splitlines() if line.strip()][-3:]
    return found, '\n'.join(tail)


def git_state():
    def out(*args):
        try:
            return subprocess.run(['git', *args], cwd=ROOT, capture_output=True, text=True,
                                  encoding='utf-8', errors='replace').stdout.strip()
        except OSError:
            return ''
    return dict(branch=out('rev-parse', '--abbrev-ref', 'HEAD'),
                commit=out('rev-parse', 'HEAD'), dirty=bool(out('status', '--porcelain')))


def run_claim(claim):
    proc, elapsed = run([sys.executable, '-m', 'pytest', *claim['tests'], '-q'])
    summary, tail = counts(proc.stdout + proc.stderr)
    return dict(id=claim['id'], title=claim['title'], requirement=claim['requirement'],
                tests=claim['tests'], passed=proc.returncode == 0, exit_code=proc.returncode,
                counts=summary, seconds=round(elapsed, 2), tail=tail)


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run_replay(workdir):
    workdir.mkdir(parents=True, exist_ok=True)
    first, second = workdir / 'replay-a.json', workdir / 'replay-b.json'
    runs = []
    for target in (first, second):
        proc, elapsed = run([sys.executable, REPLAY, '--output', str(target)])
        runs.append(dict(exit_code=proc.returncode, seconds=round(elapsed, 2),
                         stdout=proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else ''))
    a = json.loads(first.read_text(encoding='utf-8'))
    after_failures = a.get('summary', {}).get('after', {}).get('failures') or {}
    deterministic = first.read_bytes() == second.read_bytes()
    kept = ROOT / 'artifacts' / 'finals' / 'planning-acceptance-replay.json'
    shutil.copyfile(first, kept)
    shutil.rmtree(workdir, ignore_errors=True)
    passed = (deterministic and runs[0]['exit_code'] == 0 and a.get('external_calls') == 0
              and a.get('source_database_modified') is False
              and a.get('solver_status') in ('FEASIBLE', 'OPTIMAL') and not after_failures)
    return dict(passed=passed, deterministic=deterministic, sha256=sha256(kept),
                external_calls=a.get('external_calls'),
                source_database_modified=a.get('source_database_modified'),
                solver_status=a.get('solver_status'), after_failures=after_failures,
                preserved_count=a.get('summary', {}).get('preserved_count'),
                affected_count=a.get('summary', {}).get('affected_count'),
                seconds=[item['seconds'] for item in runs], artifact=kept.relative_to(ROOT).as_posix(),
                case_id=a.get('case_id'))


def run_suite():
    proc, elapsed = run([sys.executable, '-m', 'pytest', 'backend/tests', '-q'])
    summary, tail = counts(proc.stdout + proc.stderr)
    return dict(command='.venv/Scripts/python.exe -m pytest backend/tests -q',
                passed=proc.returncode == 0, exit_code=proc.returncode, counts=summary,
                seconds=round(elapsed, 2), tail=tail)


def markdown(report):
    lines = ['# 规划验收证据（决赛）', '',
             f"- 生成时间：{report['generated_at']}",
             f"- 代码版本：`{report['git']['commit']}`（分支 `{report['git']['branch']}`；工作区{'有' if report['git']['dirty'] else '无'}未提交改动）",
             f"- 运行环境：Python {report['environment']['python']} / {report['environment']['platform']}",
             '- 口径：仅离线回放与自动化测试，外部调用为 0；不代表真实车次、房价、天气或路线可用。', '',
             '## 结论与用例', '',
             '| 编号 | 决赛结论 | 验证用例 | 结果 |', '| --- | --- | --- | --- |']
    for claim in report['claims']:
        tests = '<br>'.join(f'`{item.split("::", 1)[1]}`' for item in claim['tests'])
        result = '通过' if claim['passed'] else '**失败**'
        lines.append(f"| {claim['id']} | {claim['title']} | {tests} | {result} |")
    replay = report['replay']
    lines += ['', '## 确定性回放', '',
              f"- 案例：`{replay['case_id']}`；求解状态 `{replay['solver_status']}`；外部调用 {replay['external_calls']}",
              f"- 两次运行输出逐字节一致：{'是' if replay['deterministic'] else '否'}；SHA-256 `{replay['sha256']}`",
              f"- 复核失败项：{json.dumps(replay['after_failures'], ensure_ascii=False)}；保留 {replay['preserved_count']} 项，受影响 {replay['affected_count']} 项",
              f"- 两次耗时：{replay['seconds']} 秒（确定性搜索预算）", '',
              f"原始文件：[{replay['artifact']}]({Path(replay['artifact']).name})"]
    suite = report.get('full_suite')
    if suite:
        lines += ['', '## 全量回归', '',
                  f"- 命令：`{suite['command']}`",
                  f"- 结果：{json.dumps(suite['counts'], ensure_ascii=False)}；耗时 {suite['seconds']} 秒；"
                  f"{'通过' if suite['passed'] else '**失败**'}"]
    lines += ['', '## 边界', '',
              '- 本证据不包含真实模型、真实高德、真实铁路或预订结果。',
              '- 决赛压力矩阵数据早于本轮规划修复，未在本轮重跑；引用时需同时标注代码版本。',
              '- 真实用户试用、PPT、视频与公开部署不在本轮范围内。', '']
    return '\n'.join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', type=Path, default=ROOT / 'artifacts' / 'finals')
    parser.add_argument('--full-suite', action='store_true', help='同时重跑 backend/tests 全量回归')
    args = parser.parse_args()
    claims = [run_claim(claim) for claim in CLAIMS]
    replay = run_replay(args.output_dir / '.acceptance-work')
    suite = run_suite() if args.full_suite else None
    report = dict(
        schema='finals-planning-acceptance/1',
        generated_at=datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='seconds'),
        git=git_state(),
        environment=dict(python=platform.python_version(), platform=platform.platform()),
        claims=claims, replay=replay, full_suite=suite,
        summary=dict(claims_total=len(claims), claims_passed=sum(c['passed'] for c in claims),
                     replay_passed=replay['passed'],
                     full_suite_passed=None if suite is None else suite['passed']))
    args.output_dir.mkdir(parents=True, exist_ok=True)
    (args.output_dir / 'planning-acceptance.json').write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    (args.output_dir / 'planning-acceptance.md').write_text(markdown(report), encoding='utf-8')
    failed = [c['id'] for c in claims if not c['passed']]
    print(json.dumps(dict(claims=f'{len(claims) - len(failed)}/{len(claims)}',
                          replay_passed=replay['passed'],
                          full_suite_passed=None if suite is None else suite['passed'],
                          failed=failed,
                          output=str(args.output_dir / 'planning-acceptance.json')), ensure_ascii=False))
    return 1 if failed or not replay['passed'] or (suite and not suite['passed']) else 0


if __name__ == '__main__':
    raise SystemExit(main())
