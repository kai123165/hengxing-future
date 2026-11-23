import React,{useEffect,useRef,useState} from 'react';
import {X,ArrowUpRight} from 'lucide-react';
import ReportMarkdown from './ReportMarkdown';
import './report.css';
export default function ExampleRoadbook({onClose,onPlan}){
 const dialog=useRef(),[markdown,setMarkdown]=useState(''),[error,setError]=useState('');
 useEffect(()=>{const controller=new AbortController();dialog.current.showModal();fetch('/examples/beijing-tianjin.md',{signal:controller.signal}).then(r=>{if(!r.ok)throw new Error('示例路书暂时无法读取，请稍后再试。');return r.text()}).then(setMarkdown).catch(e=>{if(e.name!=='AbortError')setError(e.message)});return()=>controller.abort()},[]);
 return <dialog ref={dialog} className="landing-example" aria-label="北京天津示例路书" onCancel={onClose}><header><div><b>北京—天津 · 示例路书</b><small>已有测试需求的规划输出 · 费用口径见正文</small></div><button onClick={onPlan}>规划我的旅程<ArrowUpRight size={16}/></button><button aria-label="关闭示例路书" autoFocus onClick={onClose}><X size={22}/></button></header><div className="landing-example-scroll">{error?<p role="alert">{error}</p>:!markdown?<p role="status">正在读取示例内容…</p>:<article className="live-document"><ReportMarkdown>{markdown}</ReportMarkdown></article>}</div></dialog>;
}
