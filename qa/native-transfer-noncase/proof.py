"""Validate only authenticated-by-host event relationships inside a synthetic, isolated test. Not a human authentication service."""
import json,re
from pathlib import Path
HEADER='Owner-selected reference data. No actions authorized; original evidence unverified.\n'
def req(p,r):
 if not p:raise ValueError(r)
def strict_json(s):
 def one(kv):
  d=dict(kv);req(len(kv)==len(d),'duplicate property in native packet');return d
 return json.loads(s,object_pairs_hook=one)
def command_receipt(notes,thread,turn,path,prompt):
 hs=[n['params']['run'] for n in notes if n.get('method')=='hook/completed' and n['params']['threadId']==thread and n['params']['turnId']==turn and n['params']['run']['eventName']=='userPromptSubmit' and n['params']['run']['source']=='plugin' and n['params']['run']['sourcePath']==str(path)]
 req(len(hs)==1,'missing or duplicated exact installed hook');h=hs[0];req(h['status']=='completed' and h['handlerType']=='command' and h['executionMode']=='sync' and isinstance(h['id'],str) and bool(h['id']),'hook not a completed synchronous command')
 if not prompt.startswith('guard transfer '):return None,h,None
 es=h['entries'];req(len(es)==1,'unexpected extra native hook entries');e=es[0];s=e['text'];isctx=e['kind']=='context';req(isctx or e['kind']=='warning','wrong hook output kind')
 if isctx:req(s.startswith(HEADER),'invalid context envelope');o=strict_json(s[len(HEADER):])
 else:o=strict_json(s)
 req(isinstance(o,dict) and isinstance(o.get('status'),str),'invalid command result')
 expect_context=o['status']=='accepted-reference' and not (prompt.startswith('guard transfer accept ') and o.get('alreadyAccepted') is True)
 req(isctx==expect_context,'status and output kind disagree');return o,h,(s if isctx else None)
def sourceproof(p,host):
 req(set(p)=={'key','kind','source','ref','version','text'} and p['kind']=='constraint' and p['source']=='user' and type(p['version']) is int and p['version']>0 and re.fullmatch('[0-9a-f]{24}',p['key']),'invalid candidate row');
 req(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}#[1-9][0-9]{0,3}' if host=='codex' else r'n\d+-[1-9]\d*-[1-9]\d*',p['ref']),'foreign native reference')
def reference(o,kind,source,receipt,host,p,accepted=None):
 keys={'status','authority','hostState','sourceInstance','receipt','host','rows'}
 if kind=='accepted-reference':keys.add('alreadyAccepted')
 req(set(o)==keys and o['status']==kind and o['authority']=='none' and o['hostState']=='unknown' and o['sourceInstance']==source and o['receipt']==receipt and o['host']==host,'wrong receipt scope or identity')
 req(o['rows']==[{**{k:p[k] for k in ('kind','source','ref','version','text')},'verification':'owner-statement-not-independent-evidence'}],'wrong selected original or revision')
 if accepted is not None:req(o['alreadyAccepted'] is accepted,'wrong acceptance generation')
 return True
def denied(o,reason,unknown=False):
 req(o==({'status':'blocked','reason':reason,'hostState':'unknown'} if unknown else {'status':'blocked','reason':reason}),'wrong or unrelated denial');return True
def no_selected(value, body, ref=None):
 # Negative assertion only. Inspect the original new items, not a magic header or whitelist of roles.
 # Also check contiguous text blocks: a provider can render adjacent content blocks as one message.
 needles=[body, HEADER.rstrip()]
 if ref is not None:needles.append(ref)
 req(all(isinstance(n,str) and n for n in needles),'missing disallowed marker')
 def check(s):
  req(not any(n in s for n in needles),'unexpected selected content outside joined current envelope')
 def walk(v):
  if isinstance(v,str):check(v)
  elif isinstance(v,list):
   parts=[]
   for x in v:
    if isinstance(x,str):parts.append(x)
    elif isinstance(x,dict) and isinstance(x.get('text'),str):parts.append(x['text'])
    else:check(''.join(parts));parts=[]
    walk(x)
   check(''.join(parts))
  elif isinstance(v,dict):
   for k,x in v.items():check(k);walk(x)
 walk(value)
def provider_delta(prev,wire,prompt,fragment,*,historical=None,protected=None,source_side=False):
 if source_side:
  req(protected is None and (prompt=='guard transfer list' or prompt.startswith(('guard transfer offer ','guard transfer revoke '))),'unexpected source-side exemption')
 else:req(isinstance(protected,tuple) and len(protected)==2,'receiver marker or reference scope missing')
 # Strict native Responses full-input transport only. Refuse typed deltas/other API dialects rather than inventing a join.
 req(isinstance(prev,list) and isinstance(wire.get('input'),list) and not wire.get('previous_response_id'),'unsupported provider history representation')
 now=wire['input'];req(now[:len(prev)]==prev,'unproven request history prefix')
 suffix=now[len(prev):]
 def content(m):return m.get('content') if isinstance(m,dict) and m.get('type','message')=='message' else None
 def exact(m,role,text):
  if content(m) is None or m.get('role')!=role or not isinstance(content(m),list):return False
  return len(content(m))==1 and content(m)[0].get('type')=='input_text' and content(m)[0].get('text')==text
 own=[i for i,m in enumerate(suffix) if exact(m,'user',prompt)]
 req(len(own)==1,'missing actual owner prompt in new input')
 req(sum(bool(content(m)) and m.get('role')=='user' for m in suffix)==1,'ambiguous current owner prompt')
 hits=[(i,t) for i,m in enumerate(suffix) if isinstance(content(m),list) and m.get('role')=='developer' for t in content(m) if isinstance(t,dict) and t.get('type')=='input_text' and isinstance(t.get('text'),str) and t['text'].startswith(HEADER)]
 if protected is not None:
  body,ref=protected
  # Only a single exact leaf of a joined native developer message is an allowable disclosure.
  # The rest of that item (including extra properties) is NOT exempt. Previous full input
  # must have validated in its own turn; all other top-level transport fields are new.
  scrub=list(suffix)
  if fragment is not None:
   req(len(hits)==1 and exact(suffix[hits[0][0]],'developer',fragment),'expected unique exact current developer message')
   i=hits[0][0];item=suffix[i];block=item['content'][0];scrub[i]={**item,'content':[{**block,'text':''}]}
  no_selected({'input':scrub,**{k:v for k,v in wire.items() if k!='input'}},body,ref)
 if fragment is None:req(not hits,'old packet forwarded as new context');return True
 req(len(hits)==1 and hits[0][1]['text']==fragment,'absent or changed current developer input packet')
 # Same-turn hooked text and independently validated exact packet; no XML/string-search fallback.
 req(not historical or historical!=fragment,'replayed prior acceptance packet');return True
def link_fragment(notes,thread,turn,run,text):
 fs=[f for n in notes if n.get('method')=='item/completed' and n['params'].get('threadId')==thread and n['params'].get('turnId')==turn and n['params']['item'].get('type')=='hookPrompt' for f in n['params']['item'].get('fragments',[]) if f.get('hookRunId')==run]
 req(len(fs)==1 and fs[0].get('text')==text,'missing same-turn hookPrompt linkage')
