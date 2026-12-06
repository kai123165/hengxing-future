import React,{useEffect,useState} from 'react';
import {Activity,ArrowUpRight,Bot,CheckCircle2,Clock3,GitBranch,History,Pencil,Play,Plus,Power,RefreshCw,Settings,ShieldCheck,Users,Workflow,X} from 'lucide-react';
import {api} from './services/api';
import AgentMembers from './AgentMembers';
import {nodes} from './nodes';
import {weatherBranchTemplate} from './workflowTemplates';
import './platform.css';
import {WorkspacePanelHeading,WorkspaceMetrics} from './WorkspacePanel';
const caps={traffic:'交通',hotel:'住宿',weather:'天气',spots:'景点',food:'餐饮',knowledge:'知识',rental:'租车'};
const agentFields=['id','name','role','capabilities','prompt','model_name','tool_ids','enabled','capacity','priority','memory_scope','memory_turns'];
const settingFields=['workflow_id','global_concurrency','run_concurrency','max_attempts','repair_rounds'];
const pick=(object,fields)=>Object.fromEntries(fields.map(k=>[k,object[k]]));
const template=(kind='parallel')=>kind==='weather-result'?weatherBranchTemplate():({id:'queries',kind,children:Object.keys(caps).filter(c=>c!=='rental').map(c=>({id:c,kind:'task',capability:c}))});
const portraits = {
  planner:{sprite:0,tone:'sage'}, traffic:{sprite:1,tone:'blue'}, hotel:{sprite:2,tone:'sand'},
  weather:{sprite:3,tone:'blue'}, spots:{sprite:4,tone:'sage'}, food:{sprite:5,tone:'rose'}, rental:{tone:'rose'},
};
const stageOrder = new Map(Object.keys(portraits).map((id,index)=>[id,index]));
const reviewers = [
  {id:'validator',sprite:6,tone:'sand',role:'独立校验',description:'按规则核对预算、时间冲突、证据和硬约束。'},
  {id:'semantic_reviewer',sprite:7,tone:'lavender',role:'语义复核',description:'用模型检查行程安排和路书表达是否符合用户意图。'},
];

function StagePortrait({id, sprite}) {
  return <div className="platform-portrait" aria-hidden="true">
    {id==='rental' ? <img src="/images/agents/lake-rental-v1.png" alt="" width="84" height="84" loading="lazy"/>
      : sprite!==undefined ? <div className="platform-portrait-sprite" style={{backgroundPosition:`${sprite%4/3*100}% ${Math.floor(sprite/4)*100}%`}}/>
      : <Bot size={31}/>}
  </div>;
}

function BuiltInReviewers({agents, pending, onOpenTrace, onEdit, onVersions}) {
  return <section className="platform-review-panel" aria-labelledby="platform-review-title">
    <header className="platform-review-header">
      <div><h2 id="platform-review-title" className="workspace-panel-section-title"><ShieldCheck size={20} aria-hidden="true"/>内置校验与复核</h2>
        <p>由路书工作流直接调用，使用本轮固定的成员版本。</p></div>
      <button className="secondary" onClick={onOpenTrace}>查看协同<ArrowUpRight size={15}/></button>
    </header>
    <div className="platform-review-grid">
      {reviewers.map(({id,sprite,tone,role,description})=>{
        const agent = agents.find(member=>member.role===id);
        const name = agent?.name || nodes.find(node=>node.id===id).alias;
        return <article className="platform-review-card" key={id} data-tone={tone}>
          <StagePortrait id={id} sprite={sprite}/>
          <div className="platform-review-profile">
            <h3>{name} <span>· {role}</span></h3>
            <p>{description}</p>
            {agent&&<div className="platform-review-actions">
              <span className="workspace-panel-chip">v{agent.version}</span>
              <button aria-label={`编辑${name}`} onClick={()=>onEdit(agent)}><Pencil size={14}/>编辑</button>
              <button aria-label={`查看${name}版本`} disabled={pending} onClick={()=>onVersions('agent',agent)}><History size={14}/>版本</button>
            </div>}
          </div>
        </article>;
      })}
    </div>
  </section>;
}

function MemberCard({agent, active, tools, pending, onEdit, onVersions, onToggle}) {
  const portrait = Object.hasOwn(portraits,agent.id) ? portraits[agent.id] : null;
  const alias = portrait && nodes.find(node=>node.id===agent.id)?.alias;
  const isPlanner = agent.role === 'planner';
  const capability = isPlanner ? '主智能体' : agent.capabilities.map(key=>caps[key]||key).join(' / ');
  const toolScope = isPlanner ? '委派专项查询' : agent.capabilities.includes('knowledge') ? '本地离线知识库'
    : agent.tool_ids.length ? agent.tool_ids.map(id=>tools.find(tool=>tool.id===id)?.name||id).join('、')
    : '继承同能力授权工具';
  return <article className="platform-card platform-member" data-tone={portrait?.tone||'sage'} data-lead={isPlanner}>
    <header className="platform-member-header">
      <StagePortrait id={agent.id} sprite={portrait?.sprite}/>
      <div className="platform-member-title"><h2>{agent.name}</h2><p>{alias&&alias!==agent.name?`${alias} · `:''}{capability}</p></div>
      <span className="platform-version">v{agent.version}</span>
    </header>
    <div className="platform-member-badges">
      <span className="workspace-panel-chip agent-enabled" data-enabled={agent.enabled}><i/>{agent.enabled?'已启用':'已停用'}</span>
      {agent.id==='rental'&&<span className="workspace-panel-chip">按需加入</span>}
    </div>
    <p className="platform-prompt">{agent.prompt||'沿用内置角色指导'}</p>
    <dl>
      <div><dt>模型</dt><dd>{agent.model_name||'继承服务配置'}</dd></div>
      <div><dt>工具范围</dt><dd>{toolScope}</dd></div>
      <div><dt>记忆</dt><dd>{agent.memory_scope==='task'?'仅当前任务':`当前会话 · 最近 ${agent.memory_turns} 次`}</dd></div>
      {!isPlanner&&<div className="platform-capacity"><dt>执行容量</dt><dd>
        <meter min={0} max={agent.capacity} value={active} aria-label={agent.name+'执行容量'}/>
        <span>{active} / {agent.capacity}</span>
      </dd></div>}
    </dl>
    <footer>
      <button onClick={onEdit}><Pencil size={14}/>编辑</button>
      <button disabled={pending} onClick={onVersions}><History size={14}/>版本</button>
      <button disabled={pending||isPlanner} onClick={onToggle}><Power size={14}/>{agent.enabled?'停用':'启用'}</button>
    </footer>
  </article>;
}

export default function PlatformConsole({engine,tools,onOpenTrace,onOpenTools,requirements}){
 const [tab,setTab]=useState('agents'),[data,setData]=useState(null),[settings,setSettings]=useState(null),[editor,setEditor]=useState(null),[history,setHistory]=useState(null),[preview,setPreview]=useState(null),[pending,setPending]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState('');
 const agents = data?.agents.slice().sort((a,b)=>(stageOrder.get(a.id)??stageOrder.size)-(stageOrder.get(b.id)??stageOrder.size)) || [];
 const editAgent = agent=>{setError('');setEditor({kind:'agent',...agent})};
 async function reload(){const d=await api('/platform');setData(d);setSettings(pick(d.settings,settingFields))}
 useEffect(()=>{let live=true;api('/platform').then(d=>{if(live){setData(d);setSettings(pick(d.settings,settingFields))}}).catch(e=>{if(live)setError(e.message)});return()=>{live=false}},[]);
 async function act(fn){setPending(true);setError('');setNotice('');try{await fn()}catch(e){setError(e.message)}finally{setPending(false)}}
 async function saveAgent(e){e.preventDefault();await act(async()=>{const body=pick(editor,agentFields);const result=await api('/platform/agents'+(editor.version?'/'+body.id+'?expected_version='+editor.version:''),body,editor.version?'PUT':'POST');await reload();setEditor(null);setNotice('成员配置已保存为 v'+result.version+'，新运行生效。')})}
 async function toggle(agent){await act(async()=>{await api('/platform/agents/'+agent.id+'?expected_version='+agent.version,{...pick(agent,agentFields),enabled:!agent.enabled},'PUT');await reload();setNotice('成员状态已更新，新运行使用新版本。')})}
 async function saveFlow(e){e.preventDefault();await act(async()=>{let root;try{root=JSON.parse(editor.json)}catch{throw Error('流程定义需要合法 JSON，请检查括号和逗号。')}const result=await api('/platform/workflows'+(editor.version?'/'+editor.id+'?expected_version='+editor.version:''),{id:editor.id,name:editor.name,description:editor.description,root},editor.version?'PUT':'POST');await reload();setEditor(null);setNotice('工作流已发布为 v'+result.version+'。')})}
 async function versions(kind,item){await act(async()=>setHistory({kind,item,items:await api('/platform/versions/'+kind+'/'+item.id)}))}
 async function restore(version){await act(async()=>{await api('/platform/restore/'+history.kind+'/'+history.item.id,{version,expected_version:history.item.version});await reload();setHistory(null);setNotice('历史内容已恢复并发布为新版本，原版本仍保留。')})}
 async function useFlow(id){await act(async()=>{await api('/platform/settings?expected_version='+data.settings.version,{...pick(data.settings,settingFields),workflow_id:id},'PUT');await reload();setNotice('新旅行规划将使用此工作流。')})}
 async function showPreview(id){await act(async()=>{const sample=requirements||{origin:'保定',destination:'青岛',departure:'2030-01-01',returning:'2030-01-03',people:2,rooms:1,budget_cents:200000,preferences:[],hard_constraints:[],version:1};setPreview({...await api('/platform/workflows/'+id+'/preview',sample),example:!requirements})})}
 if(tab==='overview')return <><div className="platform-return"><button className="secondary" onClick={()=>setTab('agents')}>返回成员配置</button><span>默认角色说明；当前注册成员与版本以配置列表为准。</span></div><AgentMembers engine={engine} tools={tools} onOpenTrace={onOpenTrace} onOpenTools={onOpenTools}/></>;
 return <div className="feature-page platform-page workspace-collection">
 <WorkspacePanelHeading title="智能体成员与编排" icon={Users} tone="sage"
   actions={<button className="secondary" disabled={pending} onClick={()=>act(reload)}><RefreshCw size={16}/>刷新</button>}>
   管理旅行伙伴的角色、工具权限和任务分工。
 </WorkspacePanelHeading>
 <nav className="platform-tabs" aria-label="成员与编排功能">{[['agents','成员与版本',Users],['flows','工作流',Workflow],['runtime','调度设置',Settings],['overview','默认角色说明',Bot]].map(([id,label,Icon])=><button key={id} className={tab===id?'active':''} aria-pressed={tab===id} onClick={()=>{setTab(id);setError('');setNotice('')}}><Icon size={16}/>{label}</button>)}</nav>
 {error&&<p className="platform-error" role="alert">{error}</p>}{notice&&<p className="platform-notice" role="status">{notice}</p>}
 {!data?<p>正在读取平台配置…</p>:<>
 {tab==='agents'&&<>
   <WorkspaceMetrics label="团队概况" items={[
     {icon:Users,label:'注册成员',value:data.agents.length},
     {icon:CheckCircle2,label:'已启用成员',value:data.agents.filter(agent=>agent.enabled).length},
     {icon:Activity,label:'执行中任务',value:data.runtime.active},
   ]}/>
   <BuiltInReviewers agents={agents} pending={pending} onOpenTrace={onOpenTrace} onEdit={editAgent} onVersions={versions}/>
   <div className="platform-toolbar">
     <div><h2 className="workspace-panel-section-title">成员配置</h2><p>新版本用于后续运行。进行中的任务继续使用原配置。</p></div>
     <button className="primary" onClick={()=>setEditor({kind:'agent',id:'',name:'',role:'specialist',capabilities:['traffic'],prompt:'',model_name:'',tool_ids:[],enabled:true,capacity:1,priority:0,memory_scope:'task',memory_turns:3})}><Plus size={16}/>注册 Agent</button>
   </div>
   <div className="platform-grid">
     {agents.filter(agent=>!reviewers.some(reviewer=>reviewer.id===agent.role)).map(agent=><MemberCard key={agent.id} agent={agent} tools={tools} pending={pending}
       active={data.runtime.per_agent[agent.id]||0}
       onEdit={()=>editAgent(agent)}
       onVersions={()=>versions('agent',agent)} onToggle={()=>toggle(agent)}/>)}
   </div>
 </>}
 {tab==='flows'&&<><div className="platform-toolbar"><p>完整旅行的查询阶段支持顺序、并行、条件、有限循环和子流程引用。保存和预览均不调用外部服务。</p><button className="primary" onClick={()=>setEditor({kind:'flow',id:'',name:'',description:'',json:JSON.stringify(template(),null,2)})}><Plus size={16}/>新增工作流</button></div><div className="platform-grid">{data.workflows.map(w=><article key={w.id} className="platform-card"><header><h2>{w.name}</h2><span>v{w.version}</span></header><p>{w.description||'代码化工作流'}</p><small>{w.id===data.settings.workflow_id?'当前默认流程':'可复用流程'} · {w.id}</small><footer><button onClick={()=>{setError('');setEditor({...w,kind:'flow',json:JSON.stringify(w.root,null,2)})}}>编辑定义</button><button disabled={pending} onClick={()=>showPreview(w.id)}><Play size={14}/>预览</button><button disabled={pending} onClick={()=>versions('workflow',w)}><History size={14}/>版本</button><button disabled={pending||w.id===data.settings.workflow_id} onClick={()=>useFlow(w.id)}>设为默认</button></footer></article>)}</div></>}
 {tab==='runtime'&&<>
   <WorkspaceMetrics label="调度概况" items={[
     {icon:Activity,label:'执行中任务',value:data.runtime.active},
     {icon:Clock3,label:'等待中任务',value:data.runtime.waiting},
     {icon:GitBranch,label:'配置版本',value:'v'+data.settings.version},
   ]}/>
   <section className="platform-section"><h2>共享队列与调度</h2><p>按任务优先级、成员能力、工具权限及空闲比例分派。</p><form onSubmit={e=>{e.preventDefault();act(async()=>{await api('/platform/settings?expected_version='+data.settings.version,settings,'PUT');await reload();setNotice('调度设置已保存，新运行生效。')})}}><div className="platform-form-grid"><label>默认工作流<select value={settings.workflow_id} onChange={e=>setSettings({...settings,workflow_id:e.target.value})}>{data.workflows.map(w=><option key={w.id} value={w.id}>{w.name}</option>)}</select></label>{[['global_concurrency','跨会话查询并发上限',12],['run_concurrency','单次运行并发上限',8],['max_attempts','任务尝试次数上限',3],['repair_rounds','方案修复轮数上限',5]].map(([key,label,max])=><label key={key}>{label}<input type="number" min={1} max={max} required value={settings[key]} onChange={e=>setSettings({...settings,[key]:Number(e.target.value)})}/></label>)}</div><button className="primary" disabled={pending}>保存调度设置</button></form></section>
 </>}
 </>}
 {editor&&<div className="modal-backdrop"><form className="modal platform-editor" role="dialog" aria-modal="true" aria-label={editor.kind==='agent'?'Agent配置':'工作流配置'} onSubmit={editor.kind==='agent'?saveAgent:saveFlow}><button type="button" className="icon-button modal-close" aria-label="关闭配置" disabled={pending} onClick={()=>setEditor(null)}><X/></button><h2>{editor.kind==='agent'?'Agent配置':'工作流配置'}{editor.version?' · v'+editor.version:''}</h2><div className="platform-form-grid"><label>唯一 ID<input required pattern="[A-Za-z0-9_-]+" maxLength={60} disabled={Boolean(editor.version)} value={editor.id} onChange={e=>setEditor({...editor,id:e.target.value})}/></label><label>名称<input required maxLength={80} value={editor.name} onChange={e=>setEditor({...editor,name:e.target.value})}/></label></div>
 {editor.kind==='agent'?<>
 {editor.role==='validator'?<p>明鉴使用程序规则核对预算、时间和证据，配置版本记录成员身份。</p>:<><label>模型名称<input maxLength={100} value={editor.model_name} onChange={e=>setEditor({...editor,model_name:e.target.value})} placeholder="留空继承当前模型；使用同一供应商配置"/></label><label>角色提示词<textarea aria-label="角色提示词" rows={5} maxLength={8000} value={editor.prompt} onChange={e=>setEditor({...editor,prompt:e.target.value})} placeholder="补充角色的工作方法和取舍原则"/></label></>}
 {editor.role==='semantic_reviewer'&&<p>新路书使用保存后的模型和角色指导。知微仍按路书流程读取需求和校验结果。</p>}
 {editor.role==='specialist'&&<><fieldset><legend>承接能力</legend>{Object.entries(caps).map(([id,name])=><label className="platform-check" key={id}><input type="checkbox" checked={editor.capabilities.includes(id)} onChange={e=>setEditor({...editor,capabilities:e.target.checked?[...editor.capabilities,id]:editor.capabilities.filter(c=>c!==id)})}/>{name}</label>)}</fieldset><fieldset><legend>可用工具服务（不选则继承同能力授权工具）</legend>{tools.map(t=><label className="platform-check" key={t.id}><input type="checkbox" checked={editor.tool_ids.includes(t.id)} onChange={e=>setEditor({...editor,tool_ids:e.target.checked?[...editor.tool_ids,t.id]:editor.tool_ids.filter(id=>id!==t.id)})}/>{t.name}</label>)}</fieldset><div className="platform-form-grid"><label>并发容量<input type="number" min={1} max={8} required value={editor.capacity} onChange={e=>setEditor({...editor,capacity:Number(e.target.value)})}/></label><label>候选优先级<input type="number" min={-100} max={100} required value={editor.priority} onChange={e=>setEditor({...editor,priority:Number(e.target.value)})}/></label></div><div className="platform-form-grid"><label>记忆策略<select value={editor.memory_scope} onChange={e=>setEditor({...editor,memory_scope:e.target.value})}><option value="task">仅当前任务</option><option value="agent_session">该成员在当前会话内的查询记忆</option></select></label><label>保留最近几次<input type="number" min={1} max={6} value={editor.memory_turns} onChange={e=>setEditor({...editor,memory_turns:Number(e.target.value)})}/></label></div></>}</>:<><label>流程说明<input maxLength={1000} value={editor.description} onChange={e=>setEditor({...editor,description:e.target.value})}/></label><div className="platform-template"><span>插入起始模板：</span>{[['parallel','并行查询'],['sequence','顺序查询'],['weather-result','按天气结果分支']].map(([kind,label])=><button type="button" key={kind} onClick={()=>setEditor({...editor,json:JSON.stringify(template(kind),null,2)})}>{label}</button>)}</div><p>执行结果条件读取前置任务，再选择满足、不满足或未知分支；预报缺失不会视作天气安全。使用天气模板后填写 ID 和名称，保存并设为默认即可用于新规划。</p><label>工作流定义 JSON<textarea className="platform-code" aria-label="工作流定义 JSON" rows={15} value={editor.json} onChange={e=>setEditor({...editor,json:e.target.value})}/></label><details><summary>节点格式与示例</summary><pre>{JSON.stringify({id:'conditional',kind:'condition',predicate:'has_preference',value:'少走路',children:[{id:'transport',kind:'task',capability:'traffic',priority:5}],otherwise:[{id:'places',kind:'subflow',workflow_id:'另一流程ID'}]},null,2)}</pre><p>repeat 节点用 times（1—3）及 children；子流程用 subflow 与 workflow_id。结果条件使用 predicate=result、source_task、result_path、operator、expected，以及 children / otherwise / on_unknown 三条路径。source_task 引用已完成的前置任务；weather.high_risk 为预报高风险信号，values 下的字段可按点号读取。循环引用、未知节点、过大流程会被拒绝。</p></details></>}
 {error&&<p className="platform-error" role="alert">{error}</p>}<div className="modal-actions"><button type="button" className="secondary" disabled={pending} onClick={()=>setEditor(null)}>取消</button><button className="primary" disabled={pending}>{pending?'保存中…':'保存并发布'}</button></div></form></div>}
 {history&&<div className="modal-backdrop"><section className="modal platform-editor" role="dialog" aria-modal="true" aria-label="配置版本历史"><button className="icon-button modal-close" aria-label="关闭版本历史" onClick={()=>setHistory(null)}><X/></button><h2>{history.item.name} · 版本历史</h2><p>恢复历史内容会发布新版本，已有运行快照保留。</p>{history.items.map(v=><details key={v.version}><summary>v{v.version} · {v.updated_at}</summary><pre>{JSON.stringify(history.kind==='agent'?pick({...v,id:v.definition_id},agentFields):v.root,null,2)}</pre><button className="secondary" disabled={pending||v.version===history.item.version} onClick={()=>restore(v.version)}>恢复此版本为新版本</button></details>)}{error&&<p className="platform-error">{error}</p>}</section></div>}
 {preview&&<div className="modal-backdrop"><section className="modal platform-editor" role="dialog" aria-modal="true" aria-label="工作流预览"><button className="icon-button modal-close" aria-label="关闭预览" onClick={()=>setPreview(null)}><X/></button><h2>工作流 v{preview.workflow_version} · 任务展开</h2><p>{preview.example?'使用示例条件：保定→青岛，2030-01-01至01-03，预算2000元。':'使用当前对话已保存的出行条件。'} 此预览只展开任务，不调用模型和工具。{preview.runtime_conditions?" 条件分支列出全部候选任务，实际运行仅执行命中的分支。":""}</p><div className="platform-table"><table><thead><tr><th>任务</th><th>能力</th><th>依赖</th><th>优先级</th><th>执行条件</th></tr></thead><tbody>{preview.tasks.map(t=><tr key={t.task_id}><td>{t.task_id}{t.publish_result===false?'（中间轮）':''}</td><td>{caps[t.capability]}</td><td>{t.dependencies.join('、')||'可直接就绪'}</td><td>{t.priority}</td><td>{t.guards?.length?t.guards.map(g=>`${g.source_task_id} → ${g.path}：${{true:"满足",false:"不满足",unknown:"未知"}[g.branch]}`).join("；"):"直接执行"}</td></tr>)}</tbody></table></div></section></div>}
 </div>
}
