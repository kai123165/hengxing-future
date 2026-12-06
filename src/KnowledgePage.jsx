import React,{useEffect,useMemo,useState} from 'react';
import {BookOpen,Plus,Search,Pencil,Trash2,X,ArrowRight,Map,MapPin,Compass,Database} from 'lucide-react';
import {api} from './services/api';
import './knowledge.css';
import {WorkspacePanelHeading,WorkspaceMetrics} from './WorkspacePanel';

export default function KnowledgePage(){
 const [data,setData]=useState(null),[query,setQuery]=useState(''),[province,setProvince]=useState(''),[limit,setLimit]=useState(30),[editor,setEditor]=useState(null),[removing,setRemoving]=useState(null),[pending,setPending]=useState(false),[error,setError]=useState(''),[test,setTest]=useState(''),[hits,setHits]=useState(null),[testing,setTesting]=useState(false);
 const load=()=>api('/knowledge').then(setData);
 useEffect(()=>{let alive=true;api('/knowledge').then(d=>{if(alive)setData(d)}).catch(e=>{if(alive)setError(e.message)});return()=>{alive=false}},[]);
 const rows=useMemo(()=>{const q=query.trim().toLowerCase();return (data?.records||[]).filter(r=>(!province||r.province===province)&&(!q||[r.city,r.province,r.intro,...r.aliases].join(' ').toLowerCase().includes(q)))},[data,query,province]);
 async function save(e){e.preventDefault();setPending(true);setError('');try{const body={province:editor.province,city:editor.city,intro:editor.intro,aliases:editor.aliasText.split(/[,，、\n]/).map(x=>x.trim()).filter(Boolean)};await api('/knowledge/records'+(editor.id?'/'+encodeURIComponent(editor.id):''),body,editor.id?'PUT':'POST');await load();setEditor(null);setHits(null)}catch(e){setError(e.message)}finally{setPending(false)}}
 async function remove(){setPending(true);setError('');try{await api('/knowledge/records/'+encodeURIComponent(removing.id),null,'DELETE');await load();setRemoving(null);setHits(null)}catch(e){setError(e.message)}finally{setPending(false)}}
 async function retrieve(e){e.preventDefault();if(!test.trim())return;setTesting(true);setError('');try{setHits((await api('/knowledge/retrieve?q='+encodeURIComponent(test))).records)}catch(e){setError(e.message)}finally{setTesting(false)}}
 return <div className="feature-page knowledge-page workspace-collection">
 <WorkspacePanelHeading icon={Database} title="RAG 知识库" tone="blue"
   actions={<button className="primary" onClick={()=>{setError('');setEditor({province:'',city:'',intro:'',aliasText:''})}}><Plus size={17}/>新增城市资料</button>}>
   路书会按目的地引用这里的资料，生成城市小记。
 </WorkspacePanelHeading>
 {error&&<p className="kb-error" role="alert">{error}</p>}
 <WorkspaceMetrics label="知识库概况" items={[
   {icon:BookOpen,label:'城市资料',value:data?.total??'—'},
   {icon:Map,label:'省级地区',value:data?.provinces.length??'—'},
   {icon:Pencil,label:'已维护条目',value:data?.custom_count??'—'},
 ]}/>
 <section className="kb-test">
   <div className="kb-test-intro"><span className="workspace-panel-icon" aria-hidden="true"><Compass size={22}/></span><div><h2>试查一座城市</h2><p>输入目的地，预览小序会引用哪段介绍。</p></div></div>
   <form onSubmit={retrieve}><input className="live-input" aria-label="测试检索目的地" placeholder="例如：青岛、邯郸" value={test} onChange={e=>setTest(e.target.value)}/><button className="secondary" disabled={testing||!test.trim()}>{testing?'检索中…':'测试检索'}<ArrowRight size={15}/></button></form>
   {hits!==null&&<div className="kb-hits" aria-live="polite">{hits.length?hits.map(r=><article key={r.id}><b>{r.city}</b><small>{r.province}</small><p>{r.intro}</p></article>):<p>没有匹配的城市资料，可以先新增条目。</p>}</div>}
 </section>
 <h2 className="workspace-panel-section-title">城市资料</h2>
 <div className="kb-filters"><label><Search size={17}/><input aria-label="搜索知识库" placeholder="搜索城市、地区或介绍内容" value={query} onChange={e=>{setQuery(e.target.value);setLimit(30)}}/></label><select className="live-input" aria-label="筛选省级地区" value={province} onChange={e=>{setProvince(e.target.value);setLimit(30)}}><option value="">全部地区</option>{data?.provinces.map(p=><option key={p}>{p}</option>)}</select><span>{data?`${rows.length} 条资料`:'正在读取资料…'}</span></div>
 <div className="kb-grid">{rows.slice(0,limit).map(r=><article className="kb-card" key={r.id}>
   <header><span className="kb-city-icon" aria-hidden="true"><MapPin size={20}/></span><div><h3>{r.city}</h3><small>{r.province}</small></div>{r.custom&&<span className="workspace-panel-chip">已维护</span>}</header>
   <p>{r.intro}</p>
   <footer><button onClick={()=>{setError('');setEditor({...r,aliasText:r.aliases.join('，')})}}><Pencil size={15}/>编辑</button><button aria-label={'删除资料：'+r.city} onClick={()=>{setError('');setRemoving(r)}}><Trash2 size={15}/>删除</button></footer>
 </article>)}</div>
 {data&&!rows.length&&<p className="kb-empty">没有找到资料，换个关键词或新增城市介绍。</p>}{rows.length>limit&&<button className="secondary kb-more" onClick={()=>setLimit(n=>n+30)}>加载更多（还有 {rows.length-limit} 条）</button>}
 {editor&&<div className="modal-backdrop"><form className="modal kb-editor" role="dialog" aria-modal="true" aria-label={editor.id?'编辑城市资料':'新增城市资料'} onSubmit={save}><button type="button" className="icon-button modal-close" aria-label="关闭资料编辑" disabled={pending} onClick={()=>setEditor(null)}><X/></button><h2>{editor.id?'编辑':'新增'}城市资料</h2><div className="kb-form-row"><label>省级地区<input className="live-input" required maxLength={80} disabled={Boolean(editor.id)} value={editor.province} onChange={e=>setEditor({...editor,province:e.target.value})}/></label><label>城市名称<input className="live-input" required maxLength={80} disabled={Boolean(editor.id)} value={editor.city} onChange={e=>setEditor({...editor,city:e.target.value})}/></label></div><label>城市介绍<textarea className="live-input" aria-label="城市介绍" required maxLength={10000} rows={8} value={editor.intro} placeholder="写一段简洁的背景故事或城市特色介绍" onChange={e=>setEditor({...editor,intro:e.target.value})}/></label><label>别名<input className="live-input" value={editor.aliasText} onChange={e=>setEditor({...editor,aliasText:e.target.value})} placeholder="多个别名用逗号分隔"/></label>{error&&<p className="kb-error" role="alert">{error}</p>}<div className="modal-actions"><button type="button" className="secondary" disabled={pending} onClick={()=>setEditor(null)}>取消</button><button className="primary" disabled={pending}>{pending?'保存中…':'保存资料'}</button></div></form></div>}
 {removing&&<div className="modal-backdrop"><section className="modal" role="dialog" aria-modal="true" aria-label="删除城市资料"><h2>删除“{removing.city}”的资料？</h2><p>删除后，新路书不再引用这条介绍，已有路书保留原内容。</p>{error&&<p role="alert">{error}</p>}<div className="modal-actions"><button className="secondary" disabled={pending} onClick={()=>setRemoving(null)}>保留</button><button className="danger-button" disabled={pending} onClick={remove}>确认删除</button></div></section></div>}
 </div>
}
