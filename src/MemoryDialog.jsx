import React,{useEffect,useState} from 'react';
import {Brain,X,RotateCcw} from 'lucide-react';
import {api} from './services/api';

const labels={origin:'出发地',destination:'目的地',departure:'出发日期',returning:'返程日期',people:'人数',rooms:'房间数',budget_cents:'总预算',preferences:'偏好',hard_constraints:'必须遵守'};
export function MemoryButton(props){return <button type="button" className="memory-toggle" aria-label="短期记忆" title="查看和清空当前对话的短期记忆" {...props}><Brain size={16}/><span>短期记忆</span></button>}
export default function MemoryDialog({sessionId,onClose,onReset}){
 const [info,setInfo]=useState(null),[loading,setLoading]=useState(true),[error,setError]=useState(''),[cleared,setCleared]=useState(false);
 useEffect(()=>{let disposed=false;api('/sessions/'+sessionId+'/memory').then(data=>{if(!disposed)setInfo(data)}).catch(e=>{if(!disposed)setError(e.message)}).finally(()=>{if(!disposed)setLoading(false)});return()=>{disposed=true}},[sessionId]);
 useEffect(()=>{const close=e=>{if(e.key==='Escape')onClose()};document.addEventListener('keydown',close);return()=>document.removeEventListener('keydown',close)},[onClose]);
 async function clear(){setLoading(true);setError('');try{setInfo(await api('/sessions/'+sessionId+'/memory',null,'DELETE'));await onReset();setCleared(true)}catch(e){setError(e.message)}finally{setLoading(false)}}
 const known=Object.entries(info?.trip_details||{}).filter(([k,v])=>labels[k]&&v!=null&&(!Array.isArray(v)||v.length));
 return <div className="modal-backdrop"><section className="modal memory-dialog" role="dialog" aria-modal="true" aria-label="短期记忆管理"><button type="button" className="icon-button modal-close" aria-label="关闭短期记忆" onClick={onClose}><X/></button><div className="memory-title"><Brain size={23}/><h2>短期记忆</h2></div><p>只在当前对话中使用最近的聊天，帮助小序理解“刚才说的”和连续追问。</p>
 {info&&<><div className="memory-metrics"><div><span>最近对话</span><strong>{info.included_turns} / {info.max_turns} 轮</strong></div><div><span>历史文本用量</span><strong>{info.used_chars.toLocaleString()} / {info.max_chars.toLocaleString()} 字符</strong></div></div><p>超过窗口的内容会退出本次上下文，原文保存在聊天记录中。刷新后可以继续，其他对话独立保存。</p><h3>随行程保留的条件</h3>{known.length?<dl className="memory-facts">{known.map(([k,v])=><div key={k}><dt>{labels[k]}</dt><dd>{k==='budget_cents'?`¥${(v/100).toLocaleString()}（全程合计）`:Array.isArray(v)?v.join('；'):String(v)}</dd></div>)}</dl>:<p className="live-muted">还没有保存出行条件。</p>}<p className="memory-clear-note">清空聊天上下文会让小序重新开始记住接下来的聊天。历史记录和已保存的出行条件会保留。</p></>}
 {loading&&<p role="status">正在整理短期记忆…</p>}{cleared&&!loading&&<p className="memory-success" role="status">已清空聊天上下文。</p>}{error&&<p role="alert" className="voice-feedback">{error}</p>}<div className="modal-actions"><button type="button" className="secondary" onClick={onClose}>返回对话</button><button type="button" className="secondary" disabled={loading||!info?.included_messages} onClick={clear}><RotateCcw size={15}/>清空聊天上下文</button></div></section></div>
}
