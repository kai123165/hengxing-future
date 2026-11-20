# 衡行未来

面向国内旅行规划的多智能体协作应用。前端使用 React 与 Vite，后端使用 FastAPI；专项 Agent 查询交通、天气和地点，工作流与共享调度器组织任务，OR-Tools 计算行程时间与费用，独立验证器复核结果，生成可阅读、导出与打印的路书。

## 功能

- 国内铁路往返规划，支持 2 至 14 天、1 至 10 人，以及日期、房间、预算和偏好确认。
- 交通、天气、住宿地点、景点和餐饮查询；满足条件时优先选择直达。
- Agent 注册与版本、工作流编排、能力与容量调度、执行事件记录。
- 地点归一化、路线约束求解、独立复核与反馈修复；费用区分查询、估算和未知。
- 风景首页、规划工作台、路书输出及本地城市知识维护。

## 快速开始（Windows 64 位）

1. 解压到固定目录，双击 **一键配置.cmd**。它准备 Python、Node.js、项目依赖并构建网页；只生成根目录的 **`.env` 配置文件**，不要求在终端输入 API，也不会启动应用。
2. 用记事本打开根目录 **`.env`**（不是 `.env.example`）。确认 `MODEL_BASE_URL`、`MODEL_NAME`，填写自己的 `MODEL_API_KEY` 与 `AMAP_API_KEY`。可选天气、铁路及搜索配置按需填写，其余保持默认或为空。保存文件，确保文件名是 `.env`，没有多出的 `.txt`。
3. **填写自己的 API 并保存后，才可以双击一键启动.cmd 运行真实规划。** 浏览器自动打开 http://127.0.0.1:8000。未填时启动器仅提示缺失字段，不在终端追问密钥。

以后直接双击“一键启动.cmd”。关闭用“一键关闭.cmd”。修改 `.env` 后先关闭再启动；再次执行“一键配置.cmd”不会覆盖已有 `.env` 或要求重新填写 API。

分发时 API 默认留空，根目录 `.env` 是配置步骤在本机生成的私有文件，不包含在压缩包和 GitHub 源码中。没有 API 也可以完成环境配置，但真实规划必须使用自己的有效凭据。

## API 该怎么配置

- **智能体模型 API 可自行选择供应商、模型及输出样式**：在 `.env` 配置模型基础地址、模型名称和自己的 Key；在智能体管理中通过“模型名称”和“角色提示词”调整成员模型及输出风格。接口须兼容项目的 Chat Completions 与 JSON 输出要求，成员模型使用同一供应商配置。
- **高德 MCP 的 API Key 需要自行注册获取**：注册高德开放平台开发者账号，创建应用，申请 **Web 服务** 类型 Key，填入 `.env` 的 `AMAP_API_KEY`。它与模型 API Key 不同，不能混用。
- **和风天气是可选项，可写也可不写**：不用时将 `QWEATHER_API_HOST`、`QWEATHER_JWT`、`QWEATHER_API_KEY` 全部留空，不影响启动的必填检查。

完整步骤、官方申请入口及配置示例见[API 配置说明](docs/API_CONFIGURATION.md)。分发包的使用顺序是：**一键配置 → 编辑 `.env` 填写自己的模型和高德 API → 一键启动**。

## 两种分发包

- 直接运行版：附带已校验的 Python 安装程序、Node.js 便携包及当前前端构建，减少首次下载；仍需联网安装项目依赖和访问外部服务，不是完全离线版。
- GitHub 源码版：保留最新源码、依赖清单与锁文件、测试、启动脚本和技术文档，排除 `.runtime/`、已安装依赖、构建产物、真实密钥和运行数据库。

Python 依赖及 Node.js 下载优先清华镜像，失败自动切换备用来源；npm 使用国内镜像并保留官方备用源。详情见[部署说明](docs/DEPLOYMENT.md)。

Linux/macOS 开发者可安装 Python 3.11/3.12、Node.js 22/24，执行 `python scripts/setup.py`，再编辑生成的 `.env`，填写自己的 API 后执行 `python scripts/run.py`；必要时使用 `python3`。

## 目录

| 路径 | 内容 |
| --- | --- |
| `src/`、`public/` | 前端源码、应用图片与示例资源 |
| `backend/app/` | API、Agent、调度、求解、验证与存储 |
| `backend/knowledge/` | 城市知识源文件及说明 |
| `backend/requirements.txt` | 后端固定版本依赖 |
| `services/railway/` | 铁路服务依赖、锁文件与接口说明 |
| `scripts/` | 安装、启动、服务配置与开发验证工具 |
| `tests/`、`backend/tests/` | 浏览器与后端测试、测试所需固定素材 |
| `docs/` | 部署、架构与功能技术文档 |

依赖通过 `backend/requirements.txt` 和两份 `package-lock.json` 安装。仓库不需要提交已安装的 `node_modules/`、`.venv/` 和构建目录 `dist/`。

## 开发与检查

前端开发：

```sh
npm run dev
```

后端及铁路服务仍需运行，Vite 将 API 代理至本机 8000 端口。修改源码后正式启动前执行 `npm run build`。

Windows 检查命令：

```powershell
.venv/Scripts/python -m pip check
.venv/Scripts/python -m pytest backend/tests -q
npm.cmd run build
```

Linux/macOS 使用 `.venv/bin/python` 和 `npm`。浏览器测试需要 Edge，部分测试访问真实模型与工具并产生服务用量，详见[部署文档](docs/DEPLOYMENT.md)。

## 配置与数据

仅提交 API 留空的 `.env.example`。真实凭据保存在自己的 `.env` 中，已由 `.gitignore` 忽略。默认运行数据在 `backend/data/`，首次运行自动创建；可用 `TRAVEL_DATA_DIR` 指定其他目录。数据库、个人会话、日志和缓存不随源码分发。

项目按本机使用设计。酒店景区库存、预订、支付、账户授权和公开多用户数据隔离尚未完成。

## 文档与第三方内容

- [安装与部署](docs/DEPLOYMENT.md)
- [功能说明](docs/current-release.md)
- [预算搜索](docs/budget-search.md)
- [行程计算](docs/planning-solver.md)
- [平台配置](docs/platform-configuration.md)
- [结果分支与修复](docs/result-branches-and-repair-benefits.md)
- [城市知识库](backend/knowledge/README.md)
- [铁路集成](services/railway/README.md)

铁路服务为开源只读集成，不是官方 12306 服务。应用图片的来源与许可记录保留于 `public/images/destinations/credits.json`。第三方依赖和素材遵守各自许可；项目自身尚未声明开源许可证。
