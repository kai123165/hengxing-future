async function toWav(blob){
 const Audio=window.AudioContext||window.webkitAudioContext;
 const context=new Audio();
 try{
  const source=await context.decodeAudioData(await blob.arrayBuffer());
  if(source.duration>121)throw new Error('录音最长两分钟，请缩短后重试。');
  const offline=new OfflineAudioContext(1,Math.ceil(Math.min(source.duration,120)*16000),16000),node=offline.createBufferSource();node.buffer=source;node.connect(offline.destination);node.start();
  const audio=await offline.startRendering(),samples=audio.getChannelData(0),buffer=new ArrayBuffer(44+samples.length*2),view=new DataView(buffer);
  const write=(offset,text)=>{for(let i=0;i<text.length;i++)view.setUint8(offset+i,text.charCodeAt(i))};
  write(0,'RIFF');view.setUint32(4,36+samples.length*2,true);write(8,'WAVE');write(12,'fmt ');view.setUint32(16,16,true);view.setUint16(20,1,true);view.setUint16(22,1,true);view.setUint32(24,16000,true);view.setUint32(28,32000,true);view.setUint16(32,2,true);view.setUint16(34,16,true);write(36,'data');view.setUint32(40,samples.length*2,true);
  samples.forEach((n,i)=>view.setInt16(44+i*2,Math.max(-1,Math.min(1,n))*(n<0?32768:32767),true));
  return new Blob([buffer],{type:'audio/wav'});
 }finally{await context.close()}
}
export class CloudRecognition{
 constructor(){this.active=true;this.abortController=new AbortController();this.chunks=[]}
 async start(){
  try{
   if(!navigator.mediaDevices?.getUserMedia||!window.MediaRecorder)throw new Error('当前浏览器不能录音，请使用系统语音输入。');
   this.stream=await navigator.mediaDevices.getUserMedia({audio:true});
   if(!this.active){this.stream.getTracks().forEach(t=>t.stop());return}
   this.recorder=new MediaRecorder(this.stream);this.recorder.ondataavailable=e=>{if(e.data.size)this.chunks.push(e.data)};
   this.recorder.onstop=()=>this.finish();this.recorder.start(1000);this.timer=setTimeout(()=>this.stop(),119000);
  }catch(e){if(this.active){this.onerror?.({error:e.name==='NotAllowedError'?'not-allowed':e.name==='NotFoundError'?'audio-capture':'recording',message:e.message});this.onend?.()}}
 }
 stop(){clearTimeout(this.timer);if(!this.recorder){this.abort();this.onend?.();return}if(this.recorder?.state==='recording'){this.onprocessing?.();this.recorder.stop()}this.stream?.getTracks().forEach(t=>t.stop())}
 abort(){this.active=false;clearTimeout(this.timer);this.abortController.abort();if(this.recorder?.state==='recording')this.recorder.stop();this.stream?.getTracks().forEach(t=>t.stop());this.chunks=[]}
 async finish(){
  if(!this.active)return;
  try{
   const blob=await toWav(new Blob(this.chunks,{type:this.recorder.mimeType}));if(!this.active)return;
   const response=await fetch('/api/voice/transcribe',{method:'POST',body:blob,headers:{'Content-Type':'audio/wav'},signal:this.abortController.signal});
   if(!response.ok)throw new Error(await response.text());
   const data=await response.json();if(this.active)this.onresult?.({results:[[{transcript:data.text}]]});
  }catch(e){if(this.active&&e.name!=='AbortError')this.onerror?.({error:'transcription',message:e.message})}
  finally{if(this.active)this.onend?.();this.active=false;this.chunks=[]}
 }
}
