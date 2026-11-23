// Serve the production build while browser tests stub every API request.
import {createServer} from 'node:http';
import {readFile} from 'node:fs/promises';
import {resolve,extname,sep} from 'node:path';
import {spawn} from 'node:child_process';

const root=resolve('dist');
const server=createServer(async(req,res)=>{
 try{
  const name=decodeURIComponent(new URL(req.url,'http://localhost').pathname);
  const path=resolve(root,'.'+(name==='/'?'/index.html':name));
  if(!path.startsWith(root+sep)){res.writeHead(403).end();return}
  const body=await readFile(path);
  res.writeHead(200,{'Content-Type':({'.html':'text/html; charset=utf-8','.js':'application/javascript','.css':'text/css','.svg':'image/svg+xml','.png':'image/png'})[extname(path)]||'application/octet-stream'});res.end(body);
 }catch{res.writeHead(404).end()}
});
await new Promise((ok,no)=>{server.once('error',no);server.listen(8000,'127.0.0.1',ok)});
try{
 for(const file of ['result-benefits-browser.mjs','repair-cycle-browser.mjs','report-quality-browser.mjs','platform-browser.mjs']){
  const code=await new Promise((ok,no)=>{const child=spawn(process.execPath,['tests/'+file],{stdio:'inherit',windowsHide:true});child.once('error',no);child.once('exit',ok)});
  if(code!==0)throw Error(file+' failed with exit '+code);
 }
}finally{await new Promise(ok=>server.close(ok))}
