export const defaultPreferences={autoOpenTrace:true,reducedMotion:false};
export function readPreferences(){try{const p=JSON.parse(localStorage.getItem('xiaoxu.preferences')||'{}');return {autoOpenTrace:typeof p?.autoOpenTrace==='boolean'?p.autoOpenTrace:true,reducedMotion:p?.reducedMotion===true}}catch{return defaultPreferences}}
