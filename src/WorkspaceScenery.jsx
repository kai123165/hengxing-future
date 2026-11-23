import React,{useEffect,useState} from 'react';
import LandingAtmosphere from './LandingAtmosphere';
import './landing.css';
import './workspace-floral.css';

export default function WorkspaceScenery({still=false}){
 const [desktop,setDesktop]=useState(()=>matchMedia('(min-width:1024px)').matches);
 useEffect(()=>{const media=matchMedia('(min-width:1024px)'),change=()=>setDesktop(media.matches);media.addEventListener('change',change);return()=>media.removeEventListener('change',change)},[]);
 if(!desktop)return null;
 return <div className={'workspace-scenery'+(still?' is-still':'')} aria-hidden="true"><div className="workspace-scenery-landscape"/><div className="workspace-scenery-wash"/><LandingAtmosphere still={still}/></div>;
}
