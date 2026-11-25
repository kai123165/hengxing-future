# 衡行未来

面向旅行规划的多智能体协作应用。专项Agent查询交通、天气和地点，工作流与共享调度器组织任务，OR-Tools计算时间和费用，独立验证器复核并反馈问题，输出可阅读、导出和打印的路书。

## 快速开始

准备64位Python 3.11或3.12、Node.js 22或24 LTS。在仓库根目录执行：

```sh
python scripts/setup.py
```

安装会创建虚拟环境，按锁文件安装后端、前端及铁路依赖，并构建页面。首次自动复制`.env.example`到`.env`，填写模型和高德凭据后运行：

```sh
python scripts/run.py
```

访问 **http://127.0.0.1:8000**，按Ctrl+C关闭。Linux/macOS必要时使用`python3`。Windows也可在安装后双击“一键启动.cmd”，用“一键关闭.cmd”关闭后台服务。

安装、开发、测试和数据说明见[部署文档](docs/DEPLOYMENT.md)。依赖从网络安装，不把`node_modules`和`.venv`上传GitHub。

## API 该怎么配置

- **智能体模型 API 可自行选择供应商、模型及输出样式**：在 `.env` 配置模型基础地址、模型名称和自己的 Key；在智能体管理中通过“模型名称”和“角色提示词”调整成员模型及输出风格。接口须兼容项目的 Chat Completions 与 JSON 输出要求，成员模型使用同一供应商配置。
- **高德 MCP 的 API Key 需要自行注册获取**：注册高德开放平台开发者账号，创建应用，申请 **Web 服务** 类型 Key，填入 `.env` 的 `AMAP_API_KEY`。它与模型 API Key 不同，不能混用。
- **和风天气是可选项，可写也可不写**：不用时将 `QWEATHER_API_HOST`、`QWEATHER_JWT`、`QWEATHER_API_KEY` 全部留空，不影响启动的必填检查。

完整步骤、官方申请入口及配置示例见[API 配置说明](docs/API_CONFIGURATION.md)。分发包的使用顺序是：**一键配置 → 编辑 `.env` 填写自己的模型和高德 API → 一键启动**。

## 当前能力

- 国内铁路往返旅行规划：2至14天、1至10人；可确认日期、房间、预算和偏好。
- 交通、天气、住宿地点、景点和餐饮查询；直达可用时优先直达。
- Agent注册与版本、结果驱动工作流、能力与容量调度、真实事件记录。
- 地点归一化、路线、约束求解与独立复核；费用区分查询、估算和未知。
- 桌面风景首页、真实工作台、路书输出及本地城市知识维护。

酒店景区库存、预订和支付为后续建设。当前是本机原型，公开多用户服务仍需账户、授权和数据隔离。

## 目录

| 目录 | 内容 |
| --- | --- |
| `src/`、`public/` | 前端源码与资源，保留图片来源署名 |
| `backend/` | API、Agent执行、调度、求解及验证，Python依赖锁文件 |
| `services/railway/` | 固定版本铁路服务和独立npm锁文件 |
| `scripts/` | 安装、启动和验证工具 |
| `tests/`、`backend/tests/` | 浏览器及后端测试、必要固定素材 |
| `docs/` | 部署和功能说明 |

`.env`、运行数据库、日志、缓存和本地恢复副本已排除Git提交。首次部署创建空数据库，不包含开发者的会话。

## 检查

```powershell
.venv/Scripts/python -m pip check
.venv/Scripts/python -m pytest backend/tests -q
npm.cmd run build
```

Linux/macOS解释器为`.venv/bin/python`。浏览器测试所需Edge和真实服务用量见部署文档。

当前实现见[版本说明](docs/current-release.md)、[行程计算](docs/planning-solver.md)、[平台配置](docs/platform-configuration.md)和[结果分支与修复](docs/result-branches-and-repair-benefits.md)。[铁路服务](services/railway/README.md)为开源只读集成，不是官方12306服务。项目未声明新的开源许可；第三方依赖及素材遵守各自许可。
