export const agentProfiles=[
  {id:'planner',alias:'小序',role:'主智能体',english:'SUPERVISOR / PLANNER',initial:'序',color:'jade',description:'听懂你的需求，拆解任务并统筹全程。协商、方案修复和路书渲染都由我负责。',skills:['需求解析','任务 DAG','人机协商','方案修复','路书渲染'],boundary:'负责规划，不代替调度器分派，不代替 Validator 验证。'},
  {id:'traffic',alias:'驿程',role:'交通查询官',english:'TRANSPORT AGENT',initial:'程',color:'blue',description:'查询往返铁路和市内路线，为车程、接驳与换乘留出合理缓冲。',skills:['铁路查询','市内路线','通行耗时'],boundary:'仅执行外部交通查询，不下单、不购票、不规划完整行程。'},
  {id:'hotel',alias:'栖栖',role:'住宿查询官',english:'STAY AGENT',initial:'栖',color:'sand',description:'关注入住区域、房间数量和费用口径，帮你把住宿安排得清清楚楚。',skills:['住宿区域','房间需求','费用估算'],boundary:'模型建议与费用估算不等同于实时房态或可订报价。'},
  {id:'weather',alias:'晴岚',role:'天气查询官',english:'WEATHER AGENT',initial:'晴',color:'sky',description:'关注气温、降雨与海风，把影响出行的天气信号交给主智能体。',skills:['天气查询','风力提示','天气风险'],boundary:'提供天气查询结果，不自行更改用户约束或修复行程。'},
  {id:'spots',alias:'山海',role:'景点查询官',english:'PLACES AGENT',initial:'山',color:'olive',description:'查询景点位置、开放信息与门票，让每个目的地都有可核对的依据。',skills:['景点位置','开放信息','门票查询'],boundary:'门票价格不等于余票；具体预约与开放状态需要来源核实。'},
  {id:'food',alias:'知味',role:'餐饮查询官',english:'DINING AGENT',initial:'味',color:'rose',description:'整理餐饮类别和费用建议，让吃饭顺路，也让花费留在预算里。',skills:['餐饮建议','费用估算','就近用餐'],boundary:'模型生成的推荐不代表已核实店铺、营业时间或价格。'},
  {id:'knowledge',alias:'知源',role:'知识检索官',english:'KNOWLEDGE AGENT',initial:'源',color:'olive',description:'从本地城市资料中检索稳定背景，为规划提供可引用的知识证据，不查询实时信息。',skills:['城市背景','本地检索','证据引用'],boundary:'只读取本地静态资料，不代表实时开放、价格、天气或库存，也不补写未收录内容。'},
 {id:'semantic_reviewer',alias:'知微',role:'语义复核官',english:'SEMANTIC REVIEW AGENT',initial:'微',color:'sky',description:'独立检查用户偏好、目的地意图、日程叙事与活动安排是否一致，不替代确定性校验。',skills:['意图一致性','叙事复核','矛盾识别'],boundary:'只做语义复核，不调用外部工具，不修改预算、时间、证据或已确认需求。'},
];
