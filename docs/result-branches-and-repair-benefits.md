# 执行结果分支与修复收益

更新日期：2026-11-18。

## 使用入口

在「智能体成员与编排 → 工作流 → 新增工作流」点击「按天气结果分支」，填写唯一ID与名称，保存后预览，再「设为默认」。新完整规划使用该流程；既有流程、运行快照与历史路书不改写。

天气模板先并行查询交通、天气、住宿与餐饮，再按天气结果选择一项景点查询：高风险时优先室内；预报完整且没有已识别的高风险信号时按偏好查询；预报不完整、字段不足或查询失败时查询室内及可灵活取消的候选，并明确天气待确认。完整预报不代表官方预警可用，也不保证未来交通、场馆或天气实际状态。

协同页面新增「执行结果分支」，可展开核对来源任务、读取字段、实际值、比较方式、所选路径和证据ID。「方案修复记录」展示每轮及首版对当前方案的比较。路书上方「查看本轮核对记录」保留完整修复历史和分支记录，刷新后仍可查看。旧运行没有这些字段时保留原展示。

## 条件定义

```json
{
  "id": "weather_choice",
  "kind": "condition",
  "predicate": "result",
  "source_task": "weather",
  "result_path": "weather.high_risk",
  "operator": "eq",
  "expected": true,
  "children": [{"id":"indoor","kind":"task","capability":"spots","inputs":{"instruction":"优先查询室内景点"}}],
  "otherwise": [{"id":"regular","kind":"task","capability":"spots"}],
  "on_unknown": [{"id":"flexible","kind":"task","capability":"spots","inputs":{"instruction":"天气待确认，提供室内及可灵活取消的候选"}}]
}
```

source_task 必须引用序列前方或前置并行批次中已完成的任务，可以写展开后的完整ID，或唯一的节点ID。循环内优先匹配当前迭代。不能读取未来任务、并行同级尚未完成的任务或可能被跳过的分支任务；发布时拒绝这些定义。

result_path 支持字典字段及列表索引的点号路径，例如 values.available、values.responses.0.result.structuredContent；不执行表达式或代码。operator 支持 eq、ne、gt、gte、lt、lte、contains、exists。布尔值和数字不混同，缺字段、空值、类型不适用与查询失败走 on_unknown；exists 专门检查字段是否存在且非空。

weather.high_risk 是从原始真实天气证据按既有天气规则生成的归一字段：有高风险信号为true；全程目的地预报含日夜天气且无已识别高风险为false；否则为未知。另有 weather.forecast_complete、weather.missing_dates、weather.alert_status。原始证据仍保留。

每个执行结果条件必须提供三条非空路径；所有候选任务总展开不超过100项。条件选择不消耗Agent执行槽，未命中任务记录为skipped；汇合节点等待三条路径完成或跳过，只接收实际执行的依赖结果。前置条件来源查询失败时保留失败证据并走未知路径，其余不受条件接管的任务维持原失败规则。

## 修复收益口径

每轮记录保留before_issues、after_issues、resolved_issues、persisting_issues、introduced_issues、downgraded_issues，按规则与具体活动、费用或约束对象匹配。优先使用结构化对象ID，其次使用诊断中的明确ID，旧诊断缺对象ID时使用原文匹配。相同标题的不同日期活动不因错误数量相同而合并。

首版只建立基线。后续每轮分别显示解决、遗留、新增及转为待核实的问题；fail变unknown不计为解决。报价变未知、遗漏费用或无来源降价时，不将预算检查消失计作节省。用户提高预算等条件变化标为新条件复核，不计作自动修复。

汇总直接比较同一运行首版与最新方案，不累计各轮解决数，防止同一问题反复出现后重复记功。记录实际执行片段耗时、tool.started与model.started次数；格式校正和模型重试计入请求。模型用量仅累计供应商实际返回的Token统计，缺失或不完整单独标明；不推算Token和金额成本。汇总耗时为具有复验结果的修复片段之和，运行总耗时与总请求另外保存在quality_metrics；未产出合法方案的失败尝试可以在运行事件中核对。

## API与验证

- 工作流预览返回runtime_conditions及任务guards，表示候选执行路径，不代表调用过工具。
- workflow.branch_decided事件和branch_decisions记录保存选择依据；task.skipped记录未执行任务。
- repair.cycle_checked事件保留repair_record和repair_summary，支持普通GET、精简GET与SSE。
- `/api/plans/{id}/quality` 返回quality.branches、quality.repair.history及summary。
- 运行结束后quality_metrics保存模型请求数、可获得的Token用量及最终修复汇总。

```powershell
.venv/Scripts/python.exe -m pytest backend/tests -q
npm.cmd run build
npm.cmd run test:result-ui
```

浏览器脚本临时在127.0.0.1:8000提供生产静态页面，拦截所有API；端口需空闲，执行完自动关闭。覆盖新增模板发布、预览、激活、分支依据、修复收益、路书历史，以及已有平台/修复/路书页面和手机布局。后端测试使用临时数据库、模型与工具替身，不代表真实云端规划成功率。
