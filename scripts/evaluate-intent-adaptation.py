#!/usr/bin/env python
"""Evaluate the deterministic intent adapter on labeled vague inputs.

The router output is scripted and labeled; no cloud model or external tool is
called. The baseline is the same router decision with the adapter disabled.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.app.intent_adaptation import evaluate  # noqa: E402

DEFAULT_CASES = ROOT / 'backend/tests/data/intent-adaptation-cases.json'
DEFAULT_OUTPUT = ROOT / 'artifacts/finals/intent-adaptation.json'


def markdown(result, source):
    summary = result['summary']
    lines = ['# 意图与提示词自适应离线评测', '',
             f"- 生成时间：{datetime.now(timezone.utc).isoformat(timespec='seconds')}",
             f"- 案例：`{source}`（{summary['cases']} 条，其中旅行 {summary['trip_cases']}、非旅行 {summary['negative_cases']}）",
             '- 口径：脚本化 Router 输出 + 同一输出的“关闭适配”基线；未调用云端模型或外部工具，`external_calls=0`。',
             '- 边界：本结果衡量确定性适配层（偏好抽取、省级归一、节奏与内容目标），不衡量云端语义 Router 的识别率。', '',
             '| 指标 | 关闭适配 | 启用适配 |', '| --- | --- | --- |',
             f"| 偏好召回 | {summary['baseline_preference_recall']:.0%} | {summary['preference_recall']:.0%} |",
             f"| 节奏判断正确率 | {summary['baseline_pace_accuracy']:.0%} | {summary['pace_accuracy']:.0%} |",
             f"| 省级目的地可直接使用 | {summary['province_baseline_ready']:.0%} | {summary['province_normalized']}/{summary['province_cases']} |",
             f"| 480 分钟可用窗口的每日最少景点目标 | {summary['target_visits_480']['baseline']} | {summary['target_visits_480']['adapted']} |",
             f"| 非旅行误加偏好 | - | {summary['negative_leaks']} |",
             f"| 原文证据校验失败 | - | {summary['guard_failures']} |", '',
             '## 逐条结果', '', '| 案例 | 原文 | 期望 | 适配后节奏 | 归一目的地 | 偏好命中 |', '| --- | --- | --- | --- | --- | --- |']
    for row in result['rows']:
        expect = row['expect']
        label = '旅行' if expect.get('plans', True) else '非旅行'
        wanted = '、'.join(expect.get('preferences', [])) or '-'
        lines.append(f"| {row['id']} | {row['text']} | {label}；节奏 {expect.get('pace', '-')}；偏好 {wanted} | "
                     f"{row['adapted']['pace']} | {row['adapted']['destination'] or '-'} | {len(row['preference_hits'])}/{len(expect.get('preferences', []))} |")
    lines += ['', f"结论：{'通过' if summary['passed'] else '未通过'}。该评测只证明固定案例下确定性适配可重复，不证明真实用户输入的端到端成功率。", '']
    return '\n'.join(lines)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--cases', type=Path, default=DEFAULT_CASES)
    parser.add_argument('--output', type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    cases = json.loads(args.cases.read_text(encoding='utf-8'))
    result = evaluate(cases)
    output = args.output if args.output.is_absolute() else ROOT / args.output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    output.with_suffix('.md').write_text(markdown(result, args.cases.relative_to(ROOT).as_posix()), encoding='utf-8')
    summary = result['summary']
    print(json.dumps({k: summary[k] for k in ('cases', 'preference_recall', 'baseline_preference_recall',
                                              'pace_accuracy', 'baseline_pace_accuracy', 'destination_accuracy',
                                              'negative_leaks', 'guard_failures', 'target_visits_480', 'passed')},
                     ensure_ascii=False, indent=2))
    return 0 if summary['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
