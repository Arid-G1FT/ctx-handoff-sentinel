// Optional adapter for the Codex hook. No model, no network and no authority inferred from stored text.
import { runTransfer } from './transfer.js'
let input=''
for await (const chunk of process.stdin) {
  input+=chunk.toString()
  if (input.length>128*1024) throw Error('oversize input')
}
const ctx=JSON.parse(input)
if(ctx.host!=='codex')throw Error('unexpected adapter')
console.log(JSON.stringify(await runTransfer(ctx,ctx.command)))
