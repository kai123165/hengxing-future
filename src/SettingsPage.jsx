import React,{useEffect,useState} from 'react';
import {Check,RefreshCw,ArrowRight} from 'lucide-react';
import {api} from './services/api';
import './knowledge.css';

export default function SettingsPage({preferences,onChange,onTools}){
 const [status,setStatus]=useState(null),[error,setError]=useState(''),[loading,setLoading]=useState(false);
 async function reload(){setLoading(true);setError('');try{setStatus(await api('/settings'))}catch(e){setError(e.message)}finally{setLoading(false)}}
 useEffect(()=>{reload()},[]);
 return <div className="feature-page settings-page"><div className="feature-heading"><div className="overline">YOUR PREFERENCES</div><h1>设置</h1><p>按你的习惯，安排小序的工作方式。</p></div>{error&&<p className="kb-error" role="alert">{error}</p>}<section className="settings-section"><h2>界面与协作</h2><label className="settings-option"><div><b>自动打开编排动画</b><p>开始查询或规划时，自动展示智能体协作过程。</p></div><input type="checkbox" role="switch" checked={preferences.autoOpenTrace} onChange={e=>onChange({...preferences,autoOpenTrace:e.target.checked})}/></label><label className="settings-option"><div><b>减少动态效果</b><p>减少界面过渡和机器人动作。</p></div><input type="checkbox" role="switch" checked={preferences.reducedMotion} onChange={e=>onChange({...preferences,reducedMotion:e.target.checked})}/></label><small className="settings-saved"><Check size={14}/>偏好自动保存在当前浏览器</small></section><section className="settings-section"><header><h2>模型与服务</h2><button className="text-button" disabled={loading} onClick={reload}><RefreshCw size={15}/>{loading?'检查中…':'刷新状态'}</button></header><dl><div><dt>云端模型</dt><dd>{status?(status.model_configured?'已配置':'未配置'):'读取中…'}</dd></div><div><dt>模型名称</dt><dd>{status?.model_name||'—'}</dd></div><div><dt>服务地址</dt><dd>{status?.provider_host||'—'}</dd></div><div><dt>官方天气预警</dt><dd>{status?(status.weather_alerts_configured?'已配置接口':'尚未配置'):'—'}</dd></div></dl><p className="settings-note">模型与密钥沿用本地服务配置，连接与工具授权在 MCP 中管理。</p><button className="secondary" onClick={onTools}>管理 MCP 服务<ArrowRight size={15}/></button></section><section className="settings-section"><h2>规划方式</h2><p>时间由小序自动安排。预算或天气在多轮尝试后仍无法解决时，再请你确认。</p><p>知识库资料保存在本地，在路书生成后补充目的地介绍。</p></section></div>
}
