# 湖畔协作台角色素材

角色插画使用内置 `image_gen` 工具生成，参考用户已确认的湖畔协作台预览。页面布局、文字、任务状态、流程连线和动画均由组件实时渲染，不包含在图片中。

- 角色图：[lake-crew-v1.png](D:/智能旅行/public/images/agents/lake-crew-v1.png)
- 格式：透明 RGBA PNG，1774 × 887，四列两行。
- 排列：第一行依次为小序、驿程、栖栖、晴岚；第二行依次为山海、知味、明鉴、知微。
- 使用位置：[LakesideStage.jsx](D:/智能旅行/src/LakesideStage.jsx)、[lakeside-stage.css](D:/智能旅行/src/lakeside-stage.css)。
- 场景继续复用项目原有的 `public/images/spring-lake.png`。

## 生成提示词

```text
Create a PRODUCTION TRANSPARENT PNG SPRITE SHEET of exactly EIGHT small full-body friendly travel-assistant robots, extracted and faithfully redesigned from the eight characters in the provided UI reference. The reference is STYLE and CHARACTER IDENTITY guidance, not a background to reproduce. This sprite sheet is a bitmap asset for a real web application. Transparent background mandatory. No UI, no scenery, no typography, no captions, no watermark, no borders, no colored background, no panel or cards.
CRITICAL LAYOUT: exact four-column by two-row rectangular grid of EIGHT EQUAL cells. Each character centered precisely in its own cell with full hat, antenna, hand props and feet visible, no overlap or crossing cell boundaries. Wide sheet, approximately 2:1 ratio. Reserve about 12% transparent padding around each character inside each cell. All characters same approximate full-body visible height and same ground baseline in their respective cells. Main leader can be same size here because UI will scale it separately. The web app will display single cells with CSS background-position; alignment must be clean. All eight cells must have one robot only. Make clean alpha edges and natural very subtle contact shadow under feet on transparent background.
Style: match reference robots closely: soft 2.5D clay/porcelain illustration, warm ivory cream body, sage-green round hands and feet, dark blue-grey rounded rectangular face display with two friendly light eyes and subtle smile, round adorable compact proportions, warm spring daylight from upper left, soft gradients, no hard chrome, no neon, no angular sci-fi armor. Gentle green joints. Keep hand props small and readable. Preserve individual headwear.
EXACT order, left-to-right:
ROW ONE CELL 1: 小序 / planner, mint green headset-like sides and curved headband, green antenna, holding a small cream folded travel map with pale green roads and a tiny coral location pin in front of torso. Same central leader as reference.
ROW ONE CELL 2: 驿程 / traffic, soft sky blue train conductor hat with tiny pale train badge, cyan eyes, holding a small blue-and-ivory timetable clipboard. Same conductor as reference.
ROW ONE CELL 3: 栖栖 / hotel, warm golden straw conical hat, amber eyes, a tiny sand-colored backpack or hotel key, welcoming pose. Same straw-hat robot as reference.
ROW ONE CELL 4: 晴岚 / weather, mint eyes, a tiny soft yellow sun with a pale blue cloud above its head as antenna accessory, relaxed little arms. Same weather robot as reference.
ROW TWO CELL 1: 山海 / sightseeing, muted sage explorer hat with one small leaf, warm light eyes, dark small binoculars held at torso, small pale green backpack. Same explorer as reference.
ROW TWO CELL 2: 知味 / food, ivory chef toque with a very subtle blush outline, pink eyes and pale pink neck scarf, holding a small sage serving cloche on one hand. Same chef as reference.
ROW TWO CELL 3: 明鉴 / validator, small gold-tipped antenna, warm amber eyes, holding a small muted gold shield with a white check and an ivory checklist. Small reviewer robot same body family.
ROW TWO CELL 4: 知微 / semantic reviewer, pale lavender accent, blue eyes, small antenna, holding a muted lavender magnifying glass and a little cream document. Small reviewer same body family.
Keep all eight distinctly recognizable, calm friendly faces, consistent scale and soft finish. Do not add any names or symbols outside their props. Full bodies must be comfortably contained within cells. The final image must be transparent, with no landscape from the reference.
```

## 小驰 · 租车查询官

小驰使用单独的透明 PNG，只有本轮分派租车任务时才加载。角色参考为已确认的小驰入场预览。 [lake-rental-v1.png](D:/智能旅行/public/images/agents/lake-rental-v1.png)

```text
Create a clean production 3D mascot sprite with a truly transparent alpha background for a website. Use the attached mockup as the character reference, extracting/recreating only the additional rental agent 小驰 standing above the blue conductor, left of the green-headset lead; it is the robot with the muted coral cap bearing a small car icon and the car-key fob. Preserve the rental mascot's exact form, color scheme and stance: a friendly cream glazed ceramic body and round rectangular head, a deep charcoal face screen with two mint eyes and a tiny smile, muted peach-coral short cap with embossed line-drawn car, pale sage joints and boot soles, holding an upright dark sage car key fob with a tiny coral inset in its left hand as visible on the viewer's right. Match the existing cream ceramic teammate material closely, product-quality soft daylight, clean edges, subtle soft contact shadow only. Full body, centered in a square sprite with about 9% empty transparent margin, front-facing or slightly three-quarter as in the mockup. Show ONE robot, no other robots, no scene, no desk, no ground plane, no text, no logo other than the simple car pictogram on the cap. Entire canvas outside the mascot and minimal soft shadow must have fully transparent alpha.
```
