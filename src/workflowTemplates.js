export function weatherBranchTemplate(){
 return {id:'weather_route',kind:'sequence',children:[
  {id:'facts',kind:'parallel',children:['traffic','weather','hotel','food'].map(capability=>({id:capability,kind:'task',capability}))},
  {id:'weather_choice',kind:'condition',predicate:'result',source_task:'weather',result_path:'weather.high_risk',operator:'eq',expected:true,
   children:[{id:'indoor',kind:'task',capability:'spots',inputs:{instruction:'预报存在高风险天气，只查询室内景点候选，说明开放和预约待核实项。'}}],
   otherwise:[{id:'regular',kind:'task',capability:'spots',inputs:{instruction:'按用户偏好查询景点，结合前置天气结果选择；未配置预警不代表没有预警。'}}],
   on_unknown:[{id:'flexible',kind:'task',capability:'spots',inputs:{instruction:'天气查询失败或预报未覆盖全程，查询室内及可灵活取消的候选，明确天气待确认，不宣称适宜户外。'}}]}
 ]};
}
