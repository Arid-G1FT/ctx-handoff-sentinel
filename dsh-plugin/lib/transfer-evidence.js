// Optional pointer intake. Never copy a test status, private file path, log or underlying evidence.
import { createHash } from 'node:crypto'
import { lstat } from 'node:fs/promises'
import { basename, dirname, join, relative } from 'node:path'
import { localAbsolute, privateDirectory, readRecord } from './card-host.js'
import { projectScope } from './project-scope.js'

const key = s=>typeof s==='string' && /^[a-zA-Z0-9][a-zA-Z0-9_.#-]{0,47}$/u.test(s)
const scopeKeys=['project','task','branch'], targetKeys=['version','snapshot','config','range']
const matches=(a,b,ks)=>a&&b&&ks.every(k=>typeof a[k]==='string'&&a[k]&&a[k]===b[k])
export async function outsideRepository(path){
  for(let cur=path;;cur=dirname(cur)){
    if (basename(cur).toLowerCase()==='.git' || await lstat(join(cur,'.git')).then(()=>true,e=>e.code==='ENOENT'?false:Promise.reject(e)))return false
    if(cur===dirname(cur))return true
  }
}
export async function evidenceRows(ctx,goal) {
  const dir=ctx.cardDirectory, id=ctx.session
  if(!localAbsolute(dir)||!key(id)||/^(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)/iu.test(id))return []
  try{
    if(!await privateDirectory(dir)||!await privateDirectory(join(dir,id))||!await outsideRepository(join(dir,id)))return []
    const bound=projectScope({header:{cwd:ctx.cwd}},{withBranch:true})
    if(!bound)return []
    const read=name=>readRecord(join(dir,id,name+'.json'),256*1024)
    const [now,card,receipts]=await Promise.all(['current','card','receipts'].map(read))
    if(!now || !localAbsolute(now.workspace)||relative(now.workspace,ctx.cwd)!=='' ||
       now.scope?.branch!==bound.branch || !matches(now.scope,card?.scope,scopeKeys) ||
       !matches(now.target,now.target,targetKeys)||now.target.version!==card.version ||
       !Array.isArray(card.items)||card.items.length>128||
       !card.items.some(r=>r?.kind==='goal'&&r.value===goal&&typeof r.source==='string'&&r.source))return []
    return card.items.flatMap(r=>{
      if(r?.kind!=='evidence'||r.shared!==true||r.private===true||!key(r.id)||!key(r.value)||!key(r.source)||
        (r.scope && !matches(r.scope,now.scope,scopeKeys))||!['test','acceptance','release'].includes(r.channel))return []
      const receipt=receipts&&Object.hasOwn(receipts,r.value)?receipts[r.value]:null
      if(!receipt||receipt.readable===false||receipt.channel!==r.channel||!['PASS','FAIL'].includes(receipt.status)||
        !matches(now.scope,receipt.scope,scopeKeys)||!matches(now.target,receipt.target,targetKeys))return []
      const versionTag=createHash('sha256').update(JSON.stringify([r.id,...targetKeys.map(k=>now.target[k]),r.channel,receipt.status])).digest('hex').slice(0,16)
      return [{kind:'evidence',status:'stated',source:'receipt-reference',ref:r.source+':'+versionTag,text:r.value,version:1}]
    })
  }catch{return []}
}
