import React,{useEffect,useRef} from 'react';

export default function LandingAtmosphere({still=false}){
 const canvas=useRef();
 useEffect(()=>{
  const el=canvas.current,ctx=el.getContext('2d'),media=matchMedia('(prefers-reduced-motion: reduce)');
  let frame,width=0,height=0,last=0,time=0,stopped=false,visible=true;
  const observer=new IntersectionObserver(entries=>{visible=entries[0].isIntersecting});observer.observe(el);
  const petals=Array.from({length:48},(_,i)=>({x:Math.random(),y:Math.random(),depth:.25+Math.random()*.75,phase:Math.random()*Math.PI*2,rotation:Math.random()*6,spin:(Math.random()-.5)*1.7,variant:i%3}));
  function resize(){const box=el.getBoundingClientRect(),ratio=Math.min(devicePixelRatio||1,1.5);width=box.width;height=box.height;el.width=Math.round(width*ratio);el.height=Math.round(height*ratio);ctx.setTransform(ratio,0,0,ratio,0,0)}
  function draw(now){
   if(stopped)return;
   frame=requestAnimationFrame(draw);
   if(document.hidden||!visible||now-last<30)return;
   const dt=Math.min((now-last)/1000,.05);last=now;time+=dt;
   ctx.clearRect(0,0,width,height);
   for(const p of petals){
    p.y+=dt*(.025+p.depth*.035);p.x+=dt*(.008+Math.sin(time*.65+p.phase)*.012+p.depth*.006);p.rotation+=dt*p.spin;
    if(p.y>1.04){p.y=-.04;p.x=Math.random()}if(p.x>1.04)p.x=-.04;if(p.x<-.04)p.x=1.04;
    const size=5+p.depth*11,flutter=Math.max(.18,Math.abs(Math.cos(time*1.9+p.phase)));
    ctx.save();ctx.translate(p.x*width+Math.sin(time+p.phase)*18,p.y*height);ctx.rotate(p.rotation);ctx.scale(flutter,1);
    ctx.globalAlpha=.35+p.depth*.48;
    const gradient=ctx.createLinearGradient(-size,0,size,size);gradient.addColorStop(0,p.variant?'#fff1f6':'#fff7e9');gradient.addColorStop(1,p.variant?'#ed95b7':'#f9bfd0');ctx.fillStyle=gradient;
    ctx.beginPath();ctx.moveTo(0,-size*.7);ctx.bezierCurveTo(size*.7,-size*.6,size*.8,size*.2,0,size*.8);ctx.bezierCurveTo(-size*.8,size*.25,-size*.55,-size*.4,0,-size*.7);ctx.fill();ctx.restore();
   }
  }
  function motion(){cancelAnimationFrame(frame);ctx.clearRect(0,0,width,height);if(!still&&!media.matches){stopped=false;last=performance.now();frame=requestAnimationFrame(draw)}else stopped=true}
  resize();motion();window.addEventListener('resize',resize);media.addEventListener('change',motion);
  return()=>{stopped=true;cancelAnimationFrame(frame);observer.disconnect();window.removeEventListener('resize',resize);media.removeEventListener('change',motion)};
 },[still]);
 return <><canvas ref={canvas} className="landing-petal-canvas" aria-hidden="true"/><div className="landing-flowers" aria-hidden="true">{Array.from({length:6},(_,i)=><div key={i} className={`landing-flower-position flower-position-${i}`}><img src="/images/spring-flowers.png" alt="" draggable="false" style={{'--flower-delay':`${-i*1.37}s`,'--flower-period':`${4.5+i*.6}s`}}/></div>)}</div></>;
}
