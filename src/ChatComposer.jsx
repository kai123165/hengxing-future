import React,{useEffect,useRef,useState} from 'react';
import {Mic,Square,Send} from 'lucide-react';
import {CloudRecognition} from './cloudRecognition';
const messages={'not-allowed':'麦克风访问未获允许，请在浏览器中允许麦克风后重试。','service-not-allowed':'浏览器语音服务不可用，请检查浏览器设置。','audio-capture':'没有检测到可用麦克风，请检查设备。','network':'语音识别服务连接失败，请检查网络，或继续打字。','no-speech':'没有识别到声音，请靠近麦克风再试。','language-not-supported':'当前语音服务不支持中文，请继续打字。'};
export default function ChatComposer({value,onChange,onSend,pending,disabled,sessionId,cloudVoice=false}){
 const recognition=useRef(null),prefix=useRef(''),composition=useRef(false),current=useRef(value);
 const [listening,setListening]=useState(false),[voiceMessage,setVoiceMessage]=useState(''),[processing,setProcessing]=useState(false);current.current=value;
 function stop(abort=false){const r=recognition.current;if(r){try{if(abort){recognition.current=null;r.onresult=null;r.onerror=null;r.onend=null;r.onprocessing=null;r.abort();setProcessing(false)}else r.stop()}catch{}}setListening(false)}
 useEffect(()=>{stop(true);composition.current=false;setVoiceMessage('');return()=>stop(true)},[sessionId]);
 useEffect(()=>{const hidden=()=>{if(document.hidden)stop(true)};document.addEventListener('visibilitychange',hidden);return()=>document.removeEventListener('visibilitychange',hidden)},[]);
 async function toggleVoice(){
  if(recognition.current){stop();return}
  const Speech=cloudVoice?CloudRecognition:window.SpeechRecognition||window.webkitSpeechRecognition;
  if(!Speech){setVoiceMessage('当前浏览器暂不支持语音转文字，请使用支持此功能的浏览器或系统语音输入。');return}
  setVoiceMessage('');prefix.current=current.current;
  const r=new Speech();recognition.current=r;r.lang='zh-CN';r.continuous=true;r.interimResults=true;
  r.onprocessing=()=>{if(recognition.current===r){setListening(false);setProcessing(true)}};
  r.onresult=e=>{if(recognition.current!==r)return;const text=Array.from(e.results).map(x=>x[0]?.transcript||'').join('');onChange(prefix.current+(prefix.current&&text?' ':'')+text)};
  r.onerror=e=>{if(recognition.current!==r)return;if(e.error!=='aborted')setVoiceMessage(messages[e.error]||e.message||'语音识别暂时不可用，请重试或继续打字。');stop(true)};
  r.onend=()=>{if(recognition.current===r){recognition.current=null;setListening(false);setProcessing(false)}};
  setListening(true);
  try{r.start()}catch{stop(true);setVoiceMessage('无法启动语音输入，请检查麦克风权限后重试。')}
 }
 function submit(e){e?.preventDefault();if(pending||disabled||processing||!current.current.trim()||composition.current)return;stop(true);onSend()}
 return <><form className="composer" onSubmit={submit}><textarea aria-label="向主智能体输入需求" rows={2} value={value} disabled={disabled||pending} onChange={e=>{if(recognition.current)stop(true);onChange(e.target.value)}} onCompositionStart={()=>{composition.current=true}} onCompositionEnd={()=>{composition.current=false}} onKeyDown={e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.nativeEvent.isComposing&&!composition.current&&e.keyCode!==229){e.preventDefault();submit()}}} placeholder="查车次、天气、地点，或让小序帮你规划旅行…"/><div className="composer-toolbar"><span className="composer-help">{processing?'正在转成文字…':listening?'正在录音，点击停止后转为文字':'Enter 发送 · Shift + Enter 换行'}</span><div className="composer-buttons"><button type="button" className={'voice-button '+(listening?'listening':'')} disabled={disabled||pending||processing} onClick={toggleVoice} aria-label={listening?'停止语音输入':'语音输入'} aria-pressed={listening} title="语音先转成文字，确认后发送">{listening?<Square size={16}/>:<Mic size={18}/>}</button><button type="submit" className="send-button" disabled={pending||disabled||processing||!value.trim()} aria-label="发送需求"><Send size={18}/></button></div></div></form>{voiceMessage&&<div className="voice-feedback" role="status">{voiceMessage}</div>}<p className="voice-disclosure">{cloudVoice?'点击后录音，结束时交给 DeepSeek 转为文字；最长两分钟，可编辑后发送。':'语音由浏览器转为文字，需要麦克风权限；文字可修改后发送。'}</p></>
}
