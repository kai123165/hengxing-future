# 安装与部署

## 环境

Node.js 22或24 LTS、Python 3.11或3.12，64位环境。现有开发环境为Windows、Python 3.11，Linux/macOS采用下面的跨平台入口；其他系统尚未在本轮实机验证。

后端完整版本锁定在`backend/requirements.txt`，前端和铁路服务分别使用各自的`package-lock.json`。依赖安装需要联网；运行真实规划需要可访问配置的模型、高德及铁路数据服务。

## 模型、高德和可选天气配置

智能体可以选择兼容的供应商、模型，并通过智能体管理中的角色提示词调整输出样式。高德 MCP 必须使用自己注册高德开发者账号后申请的 **Web 服务 Key**，填写 `AMAP_API_KEY`；不能用模型 API Key 替代。和风天气是可选扩展，可以不注册、不填写，三个 `QWEATHER_*` 变量留空即可。

详细说明和申请链接见[API 配置说明](API_CONFIGURATION.md)。先完成“一键配置”，再手动编辑 `.env` 填写模型和高德 API，保存后启动；配置过程不会在终端强制收集 Key。

## Windows 配置与启动

先双击根目录“一键配置.cmd”。它准备运行环境、创建虚拟环境、安装依赖、构建网页并生成根目录 `.env`，配置过程中不读取键盘输入、不强制填写 API，完成后不启动服务。

然后用记事本打开项目根目录 `.env`（不要修改成 `.env.txt`），确认并填写：

| 变量 | 用途 |
| --- | --- |
| `MODEL_BASE_URL` | 模型基础接口地址，通常含 `/v1`，不含 `/chat/completions` |
| `MODEL_NAME` | 供应商实际支持的模型名称 |
| `MODEL_API_KEY` | 你自己的模型 API Key，初始为空 |
| `AMAP_API_KEY` | 你自己的高德地图 API Key，初始为空 |

**配置完成后必须在 `.env` 中填写自己的 API 并保存，才可以点击“一键启动.cmd”运行真实规划。** 若配置尚缺，启动器提示缺失字段并结束，不在终端强制输入密钥。API 的有效性还取决于供应商授权和可用余额。

其他变量按 `.env.example` 注释填写；和风天气预警等可选凭据未使用时保持为空。源码分发包只带留空密钥的 `.env.example`，不携带开发者 `.env`。

再次配置会复用依赖及未变化的网页构建，完整保留已有 `.env`。关闭用“一键关闭.cmd”。更改 `.env` 后先关闭服务再启动，使新配置生效。

### 下载来源与预置环境

Python 依赖：优先 [清华 PyPI](https://mirrors.tuna.tsinghua.edu.cn/help/pypi/)，失败后依次尝试华为镜像和 PyPI 官方源。Node.js 22.x 便携版：优先 [清华 Node.js Release 镜像](https://mirrors.tuna.tsinghua.edu.cn/help/nodejs-release/)，随后官方与华为备用源。npm 包使用国内 npm 镜像，失败后使用官方 registry。安装源设置集中在 `start.ps1` 顶部，不修改系统全局的 pip/npm 配置。

Python 完整 Windows 安装程序使用已核实的华为镜像与 Python 官方来源。运行环境版本、SHA256 和下载地址记录在 `scripts/runtime-manifest.json`。下载完成或复用本地文件前，均检查固定 SHA256；此版本打包前也已验证 Python 安装程序的 Python Software Foundation 数字签名。目标电脑仅需核对固定文件哈希，不依赖其 Authenticode 在线证书链下载。

缺少 Python 时，使用当前用户安装方式放入项目 `.runtime/python`，不修改系统 PATH；Node.js 便携版解压至 `.runtime/node`。已有兼容 Python 会从项目、本机 PATH、常见安装目录和注册表查找，避免重复下载安装。安装方式参考 [Python 官方说明](https://docs.python.org/3.11/using/windows.html#installing-without-ui)。

“直接运行版”已将官方 Python 安装程序、Node.js 便携包放在 `.runtime/`，启动器校验后直接使用，不访问下载站点。“GitHub 源码版”不附带二进制文件，适合上传 GitHub。`.runtime/` 不提交 Git。

截图中的“不能为 SSL/TLS 安全通道建立信任关系”说明当前系统无法验证站点证书；检查系统日期时间、根证书更新和 HTTPS 代理。预置版跳过运行环境下载，但项目依赖安装和真实查询仍需联网；不关闭 HTTPS 证书验证。

不要把真实密钥写回准备分享的 `start.ps1`。密钥保持为空，用户在环境配置后编辑本地 `.env` 填写自己的凭据。PowerShell 脚本使用 UTF-8 BOM，兼容系统自带 Windows PowerShell 5.1，编辑时保留此编码。

## 手动安装与启动

在项目根目录执行：

```sh
python scripts/setup.py
# Linux/macOS若python指向旧版本，使用python3 scripts/setup.py
```

脚本创建`.venv`、安装后端与两套Node依赖、构建前端，并在不存在`.env`时复制示例。安装失败会停止并返回错误，不覆盖已有`.env`。

编辑`.env`：确认`MODEL_BASE_URL`和`MODEL_NAME`，将`MODEL_API_KEY`与`AMAP_API_KEY`的占位符替换为真实凭据。模型地址为兼容Chat Completions接口的基础URL，通常含`/v1`，不含`/chat/completions`。可选的和风天气配置按说明填写，未使用时留空。

```sh
python scripts/run.py
```

访问`http://127.0.0.1:8000`；铁路接口为`http://127.0.0.1:12305/mcp`。首次启动需要发现工具，稍候查看`/api/health`。前台入口按Ctrl+C结束其启动的两个进程。

Windows用户优先使用上面的完整一键流程。前台入口与一键入口选择一种，不同时启动。修改源码后执行`npm run build`再重启；修改`.env`后重启。

## 开发

后端与铁路先按上述方式启动，再另开终端：

```sh
npm run dev
```

Vite默认在5173端口，代理API至本机8000。桌面首页、`/#workspace`真实工作台和`/#preview`独立界面演示是不同入口；演示页面不代表已连接真实规划。

## 检查

Windows：

```powershell
.venv/Scripts/python -m pip check
.venv/Scripts/python -m pytest backend/tests -q
npm.cmd run build
```

Linux/macOS使用`.venv/bin/python`及`npm`。浏览器测试需安装Edge；现有脚本使用`channel: msedge`。`npm test`和部分会话测试会访问真实模型及外部工具并产生用量；纯前端测试中的接口替身与真实服务检查应分别执行。


## 数据与对外服务

默认数据在`backend/data/`，通过`TRAVEL_DATA_DIR`修改；首次启动自动初始化空数据库和默认配置。升级前备份业务数据库及checkpoint文件。仓库和源码压缩包不包含个人会话、凭据或已安装依赖。

当前应用按本机访问设计，默认只监听127.0.0.1。它尚无完整登录、会话授权和多用户隔离，不能仅修改监听地址就作为公共多用户服务。远程演示可使用SSH本地端口转发；公开服务应先完成权限和隔离建设。

## 常见问题

- 缺少OR-Tools或相关包：用项目`.venv`执行安装，不用另一套全局Python。
- 端口8000或12305已占用：关闭本项目上一实例，确认占用者后处理。
- 模型或地图未配置：检查`.env`变量名、供应商基础URL和实际密钥，重启后查看设置与MCP连接。
- 铁路无结果：核对售票日期、站点及服务状态；该服务为开源只读集成，并非官方12306服务。
- 首页有内容但无法规划：示例路书和演示界面可离线显示；真实规划需要有效服务凭据和网络。
