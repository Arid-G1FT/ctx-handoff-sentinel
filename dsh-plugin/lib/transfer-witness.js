// Source-local version only. No transcripts, external endpoints, task text or model calls.
import { createHash, randomUUID } from 'node:crypto'
import { createConnection, createServer } from 'node:net'
import { lstat, mkdir, realpath } from 'node:fs/promises'
import { homedir } from 'node:os'
import { dirname, join, relative, resolve } from 'node:path'
import { localAbsolute, privateDirectory } from './card-host.js'
import { outsideRepository } from './transfer-evidence.js'
const uuid=s=>typeof s==='string'&&/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/u.test(s)
const hex=s=>typeof s==='string'&&/^[0-9a-f]{24}$/u.test(s)
const sourceHome=()=>process.env.CTX_GUARD_SOURCE_DIR??join(homedir(),'.ctx-guard-source-checks')
async function endpoint(origin,witness,create=false){
  if(!hex(origin)||!uuid(witness))throw Error('invalid reference selector')
  const root=sourceHome()
  if(!localAbsolute(root)||resolve(root)===resolve(homedir())||relative(dirname(root),await realpath(dirname(root)))!=='')throw Error('unsafe local source')
  if(!await outsideRepository(root))throw Error('repository')
  if(create)await mkdir(root,{mode:0o700}).catch(e=>{if(e.code!=='EEXIST')throw e})
  if(!await privateDirectory(root))throw Error('not private')
  const local=createHash('sha256').update(JSON.stringify([await realpath(root),origin,witness])).digest('hex').slice(0,24)
  if(process.platform==='win32')return '\\\\.\\pipe\\ctx-guard-source-'+local
  const path=join(root,local+'.sock')
  if(Buffer.byteLength(path)>100)throw Error('socket path too long')
  return path
}

// Created only by a successful explicit source offer (never to monitor ordinary conversations).
// Queries use no request payload. Revocation flips the in-memory witness BEFORE touching any disk.
export function dshSourceWitnesses(){
  const active=new Map()
  const retire=(session,target)=>{
    const x=active.get(session)
    if(!x || (target!==undefined && target!==x.target))return false
    active.delete(session);x.live=false
    if(x.server.listening)x.server.close()
    return true
  }
  const issue=async(session,origin,target,current)=>{
    const old=active.get(session)
    if(old?.live && old.target===target && current())return old.witness
    retire(session)
    const witness=randomUUID(), x={witness,target,live:true}
    const server=createServer(socket=>{
      socket.on('error',()=>{});socket.setTimeout(500,()=>socket.destroy())
      socket.end(x.live&&active.get(session)===x&&current()?witness:'unavailable')
    })
    x.server=server;active.set(session,x)
    try{
      const path=await endpoint(origin,witness,true)
      await new Promise((good,bad)=>{server.once('error',bad);server.listen({path,readableAll:false,writableAll:false},()=>{
        server.removeListener('error',bad);good()
      })})
      server.on('error',()=>retire(session));server.unref()
      if(!x.live||!current()||active.get(session)!==x){if(server.listening)server.close();throw Error('changed source')}
      return witness
    }catch(e){if(active.get(session)===x)retire(session);throw e}
  }
  return {issue,retire,close(){for(const s of [...active.keys()])retire(s)}}
}

async function checkDsh(origin,witness){
  const path=await endpoint(origin,witness)
  return new Promise(resolveResult=>{
    let data='',socket
    const finish=v=>{clearTimeout(timer);socket?.destroy();resolveResult(v)}
    const timer=setTimeout(()=>finish(false),700)
    try{
      socket=createConnection({path})
      socket.setEncoding('utf8');socket.on('data',chunk=>{data+=chunk;if(data.length>36)finish(false)})
      socket.once('error',()=>finish(false));socket.once('end',()=>finish(data===witness))
      socket.once('close',()=>finish(false))
    }catch{finish(false)}
  })
}

async function checkCodex(origin,witness){
  // Fixed local selector; never follow a DB path or SQL taken from an exchange record.
  const root=process.env.CTX_GUARD_STATE_DIR??join(process.env.CODEX_HOME??join(homedir(),'.codex'),'ctx-guard')
  const db=join(root,'sessions.sqlite3')
  if(!localAbsolute(root)||relative(root,await realpath(root))!==''||!await outsideRepository(root))return false
  const [st,folder]=await Promise.all([lstat(db),lstat(root)])
  if(!st.isFile()||st.nlink!==1||relative(db,await realpath(db))!==''||
    (process.platform!=='win32'&&(st.uid!==process.getuid()||folder.uid!==process.getuid()||(folder.mode&0o022)!==0||(st.mode&0o022)!==0)))return false
  // No session reads, JSON extraction, history enumeration, migrations or extension loading.
  const {DatabaseSync}=await import('node:sqlite')
  const con=new DatabaseSync(db,{readOnly:true,allowExtension:false})
  try{
    con.exec('PRAGMA trusted_schema=OFF; PRAGMA query_only=ON')
    const table=con.prepare("SELECT sql FROM sqlite_schema WHERE type='table' AND name='ctx_guard_source_v1'").get()
    if(table?.sql!=='CREATE TABLE ctx_guard_source_v1 (origin TEXT PRIMARY KEY, generation TEXT NOT NULL)')return false
    return con.prepare('SELECT generation FROM ctx_guard_source_v1 WHERE origin=?').get(origin)?.generation===witness
  }finally{con.close()}
}
export async function verifySource(offer){
  if(!hex(offer?.origin)||!uuid(offer?.witness))return false
  try{return offer.host==='codex'?await checkCodex(offer.origin,offer.witness):
    offer.host==='dsh'?await checkDsh(offer.origin,offer.witness):false}catch{return false}
}
