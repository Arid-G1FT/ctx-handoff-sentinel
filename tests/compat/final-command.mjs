// Registered DSH handler invoked with a synthetic owner event; no model or network.
import { apply } from '../../dsh-plugin/index.js'
const [cwd,cards,id,source='user']=process.argv.slice(2)
const rawInput='reconcile final', commandId='fixture-cmd'
const event={seq:0,type:'command/run',data:{name:'guard',commandId,args:rawInput,source:{kind:source}}}
const session={id,header:{id,cwd,delegationDepth:0},seq:1,eventAt:()=>event}
const agent={id,session}
let handler
const ctx={agents:{roots:()=>[agent],get:()=>agent},get:()=>undefined,effect:()=>{},on:()=>{},
  logger:()=>({info(){},warn(){}}),sessionProjections:{register(){},stateOf(){return {}}},
  commands:{register(c){if(c.name==='guard')handler=c.handler}}}
apply(ctx,{taskCardDir:cards,autoProbe:false})
console.log(JSON.stringify(await handler({agent,rawInput,commandId})))
