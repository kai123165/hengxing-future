export const nodes = [
  {id:'router',name:'Intent Router',label:'轻量意图路由',kind:'route'},
  {id:'planner',alias:'小序',name:'Supervisor / Planner',label:'需求解析 · 规划 · 修复 · 协商',kind:'planner'},
  {id:'scheduler',name:'Adaptive Scheduler',label:'依赖就绪 · 能力匹配 · 并发控制',kind:'scheduler'},
  {id:'engine',name:'LangGraph',label:'状态传递与子图执行',kind:'engine'},
  {id:'traffic',alias:'驿程',name:'交通查询官',label:'12306 / 高德 MCP',kind:'agent'},
  {id:'hotel',alias:'栖栖',name:'住宿查询官',label:'高德地点 / 住宿分析',kind:'agent'},
  {id:'weather',alias:'晴岚',name:'天气查询官',label:'高德 MCP',kind:'agent'},
  {id:'spots',alias:'山海',name:'景点查询官',label:'高德 / 门票联网查询',kind:'agent'},
  {id:'food',alias:'知味',name:'餐饮查询官',label:'高德周边 / 餐饮分析',kind:'agent'},
  {id:'validator',alias:'明鉴',name:'Validator',label:'独立预算 · 时间 · 资源校验',kind:'validator'},
  {id:'output',name:'路书输出',label:'由 Supervisor 渲染 Markdown',kind:'output'},
];
