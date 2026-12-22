import { execFile } from 'node:child_process'
import { existsSync, mkdirSync, symlinkSync } from 'node:fs'
import { delimiter,join } from 'node:path'
export function withoutNode(base){
  const env={...base}
  const key=Object.keys(env).find(k=>k.toUpperCase()==='PATH')
  if(key){
    const dirs=env[key].split(delimiter)
    // On Linux git and node may share /usr/bin. Remove Node only, not Git; otherwise
    // the fixture tests missing Git scope rather than an accepted P1 source update.
    if(process.platform!=='win32'){
      const git=dirs.map(d=>join(d,'git')).find(p=>existsSync(p))
      if(!git)throw Error('fixture needs git')
      const only=join(base.CTX_GUARD_SOURCE_DIR,'git-only')
      mkdirSync(only,{recursive:true,mode:0o700})
      if(!existsSync(join(only,'git')))symlinkSync(git,join(only,'git'))
      env[key]=only
    }else env[key]=dirs.filter(dir=>!existsSync(join(dir,'node.exe'))).join(delimiter)
  }
  return env
}
export function hook(python, script, payload, env=process.env){
  return new Promise((resolve,reject)=>{
    const child=execFile(python,['-B',script],{env,encoding:'utf8',timeout:15000,maxBuffer:256*1024},(e,out,stderr)=>{
      if(e)return reject(Error('synthetic hook failed: '+stderr))
      try{resolve(JSON.parse(out))}catch(err){reject(err)}
    })
    child.stdin.end(JSON.stringify(payload))
  })
}
