import {useEffect} from 'react';

export default function useLandingDepth(root,intro,stage,still){
 useEffect(()=>{
  const el=root.current,scene=stage.current,media=matchMedia('(prefers-reduced-motion: reduce)');
  let frame=0,x=0,y=0,targetX=0,targetY=0;
  function paint(){
   frame=0;const reduced=still||media.matches;
   x=reduced?0:x+(targetX-x)*.1;y=reduced?0:y+(targetY-y)*.1;
   const box=intro.current.getBoundingClientRect(),distance=Math.max(1,intro.current.offsetHeight-scene.offsetHeight);
   const progress=reduced?0:Math.min(1,Math.max(0,-box.top/distance));
   const styles={'--scene-scale':1.055+progress*.14,'--far-x':`${x*10}px`,'--far-y':`${y*6+progress*35}px`,'--shore-x':`${-x*16}px`,'--shore-y':`${-y*10-progress*65}px`,'--flower-x':`${-x*28}px`,'--flower-y':`${-y*13-progress*105}px`,'--hero-depth':`${-progress*100}px`,'--hero-opacity':1-progress*.88,'--scene-rx':`${-y*1.5}deg`,'--scene-ry':`${x*2}deg`,'--journey-progress':progress};
   for(const [key,value] of Object.entries(styles))el.style.setProperty(key,String(value));
   if(!reduced&&(Math.abs(targetX-x)>.001||Math.abs(targetY-y)>.001))frame=requestAnimationFrame(paint);
  }
  function request(){if(!frame)frame=requestAnimationFrame(paint)}
  function pointer(e){const r=scene.getBoundingClientRect();targetX=(e.clientX-r.left)/r.width-.5;targetY=(e.clientY-r.top)/r.height-.5;request()}
  function leave(){targetX=targetY=0;request()}
  window.addEventListener('scroll',request,{passive:true});window.addEventListener('resize',request);scene.addEventListener('pointermove',pointer);scene.addEventListener('pointerleave',leave);media.addEventListener('change',request);request();
  return()=>{cancelAnimationFrame(frame);window.removeEventListener('scroll',request);window.removeEventListener('resize',request);scene.removeEventListener('pointermove',pointer);scene.removeEventListener('pointerleave',leave);media.removeEventListener('change',request)};
 },[root,intro,stage,still]);
}
