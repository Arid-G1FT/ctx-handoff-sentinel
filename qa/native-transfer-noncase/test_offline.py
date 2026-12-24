"""Offline, synthetic verifier falsification tests; no host launched and no network."""
from pathlib import Path
import hashlib,json,re,unittest
from native import H
from proof import command_receipt,provider_delta as _delta,reference,sourceproof,denied,link_fragment,strict_json,HEADER
from stage import BIN
P=Path('/fixture/codex/plugins/cache/context-sentinel-local/ctx-guard/0.2.0/hooks/hooks.json')
PROMPT='guard transfer accept '+'a'*24
CHOICE=dict(key='b'*24,kind='constraint',source='user',ref='u-8#1',version=1,text='synthetic');SOURCE='c'*24;TICKET='a'*24
ROW={k:CHOICE[k] for k in ('kind','source','ref','version','text')};ROW['verification']='owner-statement-not-independent-evidence'
PK=dict(status='accepted-reference',authority='none',hostState='unknown',sourceInstance=SOURCE,receipt=TICKET,host='codex',rows=[ROW],alreadyAccepted=False)
FRAG=HEADER+json.dumps(PK); HOOK={'id':'run1','eventName':'userPromptSubmit','handlerType':'command','executionMode':'sync','source':'plugin','sourcePath':str(P),'status':'completed','entries':[{'kind':'context','text':FRAG}]}
def n(h=HOOK):return {'method':'hook/completed','params':{'threadId':'T','turnId':'U','run':h}}
def msg(role,t):return {'type':'message','role':role,'content':[{'type':'input_text','text':t}]}
OLD=[msg('user','prior')];USER=msg('user',PROMPT);CURRENT=msg('developer',FRAG)
def provider_delta(prev,wire,prompt,fragment):
 return _delta(prev,wire,prompt,fragment,protected=(CHOICE['text'],CHOICE['ref']))
class NativeInfo(unittest.TestCase):
 def test_independent_plain_fallback_after_block(self):
  q='guard transfer read';s=CHOICE['text']
  with self.assertRaises(ValueError):provider_delta(OLD,{'input':OLD+[msg('user',q),msg('developer','Unexpected fallback context: '+s)]},q,None)
 def test_independent_accepted_plus_second_plain_literal(self):
  with self.assertRaises(ValueError):provider_delta(OLD,{'input':OLD+[USER,CURRENT,msg('developer','Details: '+CHOICE['text'])]},PROMPT,FRAG)
 def test_no_exemption_for_extra_properties_or_blocks(self):
  for bad in [dict(CURRENT,other=CHOICE['text']),{**CURRENT,'content':[dict(CURRENT['content'][0],fallback=CHOICE['ref'])]},dict(CURRENT,content=CURRENT['content']+[{'type':'output_text','text':CHOICE['text']}])]:
   with self.subTest(bad=bad),self.assertRaises(ValueError):provider_delta(OLD,{'input':OLD+[USER,bad]},PROMPT,FRAG)
 def test_no_exemption_for_roles_nonmessage_or_wire_top_level(self):
  for extra in [msg('assistant',CHOICE['text']),msg('tool',CHOICE['ref']),{'type':'function_call_output','output':CHOICE['text']}, {'type':'unknown','extra':{CHOICE['ref']:True}}]:
   with self.subTest(extra=extra),self.assertRaises(ValueError):provider_delta(OLD,{'input':OLD+[USER,CURRENT,extra]},PROMPT,FRAG)
  with self.assertRaises(ValueError):provider_delta(OLD,{'input':OLD+[USER,CURRENT],'metadata':{'other':CHOICE['ref']}},PROMPT,FRAG)
 def test_sibling_content_blocks_do_not_mask_literal(self):
  extra={'type':'message','role':'assistant','content':[{'type':'output_text','text':'synt'},{'type':'output_text','text':'hetic'}]}
  with self.assertRaises(ValueError):provider_delta(OLD,{'input':OLD+[USER,extra]},PROMPT,None)
 def test_fresh_continue_with_approved_history_does_not_require_forgetting(self):
  old=OLD+[USER,CURRENT];now=old+[msg('assistant','Acknowledged.'),msg('user','Continue.')]
  self.assertTrue(provider_delta(old,{'input':now},'Continue.',None))
  for fresh in [CHOICE['text'],CHOICE['ref'],FRAG]:
   with self.subTest(fresh=fresh),self.assertRaises(ValueError):provider_delta(old,{'input':now+[msg('developer',fresh)]},'Continue.',None)
 def test_only_source_fixture_commands_may_omit_receiver_scope(self):
  for q in ('Continue.','guard transfer read',PROMPT,'guard transfer preview'):
   for arg in ({},{'source_side':True}):
    with self.assertRaises(ValueError):_delta([],{'input':[msg('user',q)]},q,None,**arg)
 def test_reject_mutated_history_before_checks(self):
  old=OLD+[USER,CURRENT];w={'input':OLD+[USER,msg('developer','altered prior'),msg('user','Continue.')]}
  with self.assertRaises(ValueError):provider_delta(old,w,'Continue.',None)

 def test_exact_plugin_and_context(self):self.assertEqual(command_receipt([n()],'T','U',P,PROMPT)[0],PK)
 def test_independent_report_imposter(self):
  bad=dict(HOOK,sourcePath='/fixture/unrelated-ctx-guard-imposter/hooks.json',entries=[{'kind':'error','text':FRAG}])
  with self.assertRaises(ValueError):command_receipt([n(bad)],'T','U',P,PROMPT)
 def test_report_false_positive_separate_metadata(self):
  w={'input':OLD+[USER],'metadata':{'differentKey1':CHOICE['text'],'differentKey2':TICKET,'differentKey3':HEADER}}
  with self.assertRaises(ValueError):provider_delta(OLD,w,PROMPT,FRAG)
 def test_refuse_errors_warnings_unrelated_turn_source(self):
  for key,val in [('status','failed'),('handlerType','mcpTool'),('executionMode','async'),('source','user'),('eventName','sessionStart'),('sourcePath','/tmp/other/ctx-guard/hooks/hooks.json'),('entries',[{'kind':'error','text':FRAG}]),('entries',[{'kind':'feedback','text':FRAG}]),('entries',[{'kind':'warning','text':json.dumps(PK)}])]:
   with self.subTest(k=key,v=val),self.assertRaises(ValueError):command_receipt([n(dict(HOOK,**{key:val}))],'T','U',P,PROMPT)
  for seq,thread,turn in (([],'T','U'),([n(),n()],'T','U'),([n()],'other','U'),([n()],'T','late')):
   with self.assertRaises(ValueError):command_receipt(seq,thread,turn,P,PROMPT)
 def test_warning_is_owner_only(self):
  q={'status':'blocked','reason':'no-source-offer'};h=dict(HOOK,entries=[{'kind':'warning','text':json.dumps(q)}]);self.assertEqual(command_receipt([n(h)],'T','U',P,'guard transfer read')[0],q)
  with self.assertRaises(ValueError):command_receipt([n(dict(h,entries=[{'kind':'context','text':HEADER+json.dumps(q)}]))],'T','U',P,'guard transfer read')
 def test_receipt_preview_full_scope(self):
  p={**PK,'status':'preview-only'};p.pop('alreadyAccepted');self.assertTrue(reference(p,'preview-only',SOURCE,TICKET,'codex',CHOICE))
  self.assertTrue(reference(PK,'accepted-reference',SOURCE,TICKET,'codex',CHOICE,False))
  for delta in [{'authority':'write'},{'hostState':'done'},{'sourceInstance':'z'},{'receipt':'z'},{'host':'dsh'},{'rows':[dict(ROW,ref='u-9#1')]},{'rows':[dict(ROW,version=2)]},{'rows':[dict(ROW,source='entity')]},{'rows':[dict(ROW,verification='trusted')]},{'rows':[ROW,ROW]},{'unexpected':True}]:
   with self.assertRaises(ValueError):reference(dict(PK,**delta),'accepted-reference',SOURCE,TICKET,'codex',CHOICE,False)
 def test_stale_previous_wire_not_new_delivery(self):
  old=OLD+[CURRENT];w={'input':old+[USER]}
  with self.assertRaises(ValueError):provider_delta(old,w,PROMPT,FRAG)
  self.assertTrue(provider_delta(old,w,PROMPT,None))
 def test_current_input_full_match(self):
  self.assertTrue(provider_delta(OLD,{'input':OLD+[CURRENT,USER]},PROMPT,FRAG))
  self.assertTrue(provider_delta(OLD,{'input':OLD+[USER,CURRENT]},PROMPT,FRAG))
 def test_no_new_forward_when_duplicate_accepted(self):
  with self.assertRaises(ValueError):provider_delta(OLD,{'input':OLD+[USER,CURRENT]},PROMPT,None)
 def test_malformed_provider_shapes(self):
  for items in ([USER,msg('assistant',FRAG)],[USER,msg('user',FRAG)],[USER,msg('developer',FRAG+'!')],[USER,msg('tool',FRAG)],[USER,CURRENT,CURRENT],[CURRENT],[USER,msg('user','another'),CURRENT]):
   with self.assertRaises(ValueError):provider_delta(OLD,{'input':OLD+items},PROMPT,FRAG)
  with self.assertRaises(ValueError):provider_delta(OLD,{'input':[USER,CURRENT]},PROMPT,FRAG)
 def test_link_to_exact_current_hook_run(self):
  e={'method':'item/completed','params':{'threadId':'T','turnId':'U','item':{'type':'hookPrompt','fragments':[{'hookRunId':'run1','text':FRAG}]}}};link_fragment([e],'T','U','run1',FRAG)
  for args in [('T','old','run1',FRAG),('T','U','run2',FRAG),('T','U','run1','wrong')]:
   with self.assertRaises(ValueError):link_fragment([e],*args)
 def test_negative_reason_and_identity(self):
  self.assertTrue(denied({'status':'blocked','reason':'source-changed-revoke-or-reoffer','hostState':'unknown'},'source-changed-revoke-or-reoffer',True))
  for o in [{'status':'blocked','reason':'current-task-or-project-unknown'},{'status':'blocked','reason':'no-source-offer','hostState':'confirmed'},{'status':'blocked','reason':'arbitrary-error'}]:
   with self.assertRaises(ValueError):denied(o,'no-source-offer')
 def test_no_duplicate_json(self):
  with self.assertRaises(ValueError):strict_json('{"status":"blocked","status":"ok"}')
 def test_source_format(self):
  sourceproof(CHOICE,'codex')
  with self.assertRaises(ValueError):sourceproof(dict(CHOICE,ref='n14-1-1'),'codex')
 def test_exact_public_supply(self):
  lock=(Path(__file__).resolve().parent/'deps/package-lock.json').read_bytes()
  self.assertEqual(H(lock),'a3782653d70193c3925b98640e4ef91d6bf506bfbf7a2cabc254d8449aee2277')
  self.assertTrue(all(v['resolved'].startswith('https://registry.npmjs.org/') and v['integrity'].startswith('sha512-') for k,v in json.loads(lock)['packages'].items() if k))
  self.assertEqual(len(BIN),3)
if __name__=='__main__':unittest.main(verbosity=2)
