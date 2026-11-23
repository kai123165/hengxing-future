// Start only the pinned, local railway executable. Never forward model or map keys.
import {spawn} from 'node:child_process';
import {mkdirSync,openSync} from 'node:fs';
import {fileURLToPath} from 'node:url';
import path from 'node:path';
const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'..');
const dir=path.join(root,'backend/data/services');mkdirSync(dir,{recursive:true});
const env={};for(const key of ['SystemRoot','SYSTEMROOT','WINDIR','PATH','Path','TEMP','TMP','USERPROFILE','APPDATA','LOCALAPPDATA','NODE_EXTRA_CA_CERTS'])if(process.env[key])env[key]=process.env[key];
const child=spawn(process.execPath,[path.join(root,'services/railway/node_modules/12306-mcp/build/index.js'),'--host','127.0.0.1','--port','12305'],{cwd:root,env,detached:true,windowsHide:true,stdio:['ignore',openSync(path.join(dir,'railway.stdout.log'),'a'),openSync(path.join(dir,'railway.stderr.log'),'a')]});
child.unref();console.log('Railway PID: '+child.pid);
