# 桌面端旅行首页

访问 `/` 或 `/#home` 显示风景首页；`/#workspace` 直接进入原工作台。桌面首页以1024px为入口界限，小屏沿用原工作台，不新增手机端设计。

## 使用

- 顶部“开始规划”和主按钮将首页已填写的地点、日期带入新对话的出行条件卡。日期可留空，到工作台补齐；仅填出发日期时默认三天，可继续修改。
- 点击入口不会发起查询或修改原有对话。确认完整条件后才按原流程开始规划。
- “探索目的地”可选择示例目的地；“我的路书”“智能体协作”打开原有功能。
- “看看示例路书”读取已有北京—天津测试输出，无额外模型或工具调用。
- 工作台左上角品牌可返回首页；浏览器前进后退和工作台直达入口可用。首页与已打开工作台切换时保留工作台状态。

## 动效

透明前景花簇独立成层，以根部为支点，按不同周期与相位摆动。Canvas花瓣独立计算下落、横向风摆、翻转及旋转。湖面光带缓慢变化，风景有轻微呼吸缩放。装饰层不截获点击；遵循系统减少动态效果偏好及应用设置，页面卸载清理动画。

## 滚动与空间感

桌面首页扩展为纵向可滚动页面。首屏采用粘性场景，滚动推进镜头，远景、近岸与前景花簇使用不同幅度的位移；鼠标移动引起轻微视差与规划栏透视变化。这里使用CSS透视与分层效果，不依赖WebGL三维模型。

下方包括目的地横向卡片、规划流程及底部入口。卡片支持鼠标拖动、箭头浏览、鼠标悬停倾斜；选定目的地后返回顶部并填入表单。目的地卡片已替换为对应地点的摄影图。向下滑动按钮可直接进入目的地章节。花瓣在场景离开视区时暂停绘制，减少后台负担；减少动态效果模式取消粘性推进和透视动画。

## 下半页衔接与摄影

首屏底部用雾化渐变过渡到浅雾绿底。目的地、规划说明和底部开始按钮采用连续底色，取消之前深绿—浅绿—深绿的大块切换；缩短留白和重复宣传，增加实景照片及通往原智能体协同页面的入口。

卡片选图：青岛红瓦与海岸（Hat Trick / Unsplash）、西安钟楼夜景、九寨沟五花海、天津海河夜景。首屏仍为此前生成的独立风景素材；目的地卡片使用实际摄影，不以生成图冒充实景。底部“摄影与图片来源”可查看作者、原图和许可，记录保存在 `public/images/destinations/credits.json`。青岛照片下载脚本为 `scripts/fetch-landing-photo.py`，其余摄影沿用 `scripts/fetch-preview-photos.py` 获取的资产。

下半页样式独立保存在 `src/landing-journey.css`，已经移除原插画和旧深色区块样式。构建与首页浏览器检查通过；`.qa/landing-journey-check.mjs` 额外核对摄影加载、来源弹窗和 1600 / 1280 / 1024 桌面宽度。截图在 `output/homepage-scene-transition.png` 和 `output/homepage-photo-journey.png`。

## 素材与生成记录

本轮使用内置图像生成工具，无CLI/API额外生成流程。项目使用的独立资产已保存到工作区：

- `public/images/spring-lake.png`：由此前首页效果图生成的无文字湖景背景。
- `public/images/spring-flowers.png`：带真实透明通道的前景花簇。
- `public/examples/beijing-tianjin.md`：已有测试路书副本，不代表预订订单。

以下保留实际生成提示词，供后续复现方向。

### 湖景背景提示词

Edit this website mockup into a clean landscape-only background asset for the same website. Remove ALL text, logos, icons, buttons, form fields, glass panels, navigation, pills, dark bottom overlay and every UI element. Seamlessly reconstruct the natural scenery behind them. Preserve the existing original landscape composition and visual style: clear blue sky and large luminous white clouds in upper half, pink cherry blossom framing at both upper corners and sides, distant green hills and elegant Chinese pavilion on the left, small white stone bridge on the right, calm reflective lake in middle, pink and white flowers in the foreground. Soft photorealistic cinematic spring daylight. No people, no text, no lettering, no watermark, no UI, no frames. Keep the center sky and lake relatively open for the website's real HTML text. Wide 16:10 composition, crisp detailed high resolution.

### 透明花簇提示词

Create a photorealistic botanical foreground cutout asset with a genuinely TRANSPARENT background. A small loose cluster of 5 delicate spring meadow flowers: two pink cosmos flowers and three white daisies with yellow centers, with thin curved natural green stems and a few small green leaves. Entire plants visible, stems emerge from the bottom edge, flowers sit at different heights between the middle and top of the composition. One large pink cosmos blossom faces camera, another slightly angled. Sunlit silky petals, very fine green stems, realistic natural textures. Airy sparse composition with transparent gaps all around and between the stems. Palette matches a luminous pink cherry blossom meadow by a blue lake. Soft cinematic daylight from upper left. Portrait-like composition approximately 3:4. No ground, no grass bed, no sky, no vase, no container, no shadow plane, no border, no text, no interface. This transparent asset will be anchored at its bottom center and individually swayed in CSS over a landscape background. Do not make a rectangular photo; preserve real alpha transparency.

## 验证

`npm.cmd run build` 构建；运行网站后执行 `npm.cmd run test:landing`。浏览器测试拦截业务API，验证花簇transform随时间变化、Canvas帧变化、目的地选择、示例阅读、条件传递、原对话保护、用户确认前不发起规划、路由与减少动效设置。原工作台浏览器测试从 `/#workspace` 进入。


维护说明（2026-11-19）：历史截图及临时检查脚本已清理；本文中的output与.qa路径为测试运行输出，不随源码发布。当前可执行的浏览器检查以tests目录为准。
