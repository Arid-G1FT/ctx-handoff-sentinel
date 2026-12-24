"""Hosted, isolated two-native-CLI transport canary. Cannot be run in this Dot VM."""
from pathlib import Path
import argparse,contextlib,hashlib,http.server,json,os,queue,re,shutil,socket,subprocess as sp,sys,tempfile,threading,time
from stage import require
from proof import HEADER,command_receipt,reference,denied,sourceproof,provider_delta,link_fragment,strict_json,no_selected
D=Path(__file__).resolve().parent
REV='b2385e691701074bea1022b5c0dedf371ddc30fe'
GOAL='Please prepare a timetable.'; TEXT='未经我批准，不得发布'
def H(x):
 if not isinstance(x,bytes):x=json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()
 return hashlib.sha256(x).hexdigest()
class Local(http.server.BaseHTTPRequestHandler):
 def log_message(self,*args):pass
 def do_POST(self):
  n=int(self.headers.get('Content-Length',0))
  if self.path!='/v1/responses' or not 0<n<=1_500_000 or self.headers.get('Authorization'):return self.send_error(400)
  b=self.rfile.read(n);j=json.loads(b);self.server.seen.append(j)
  i=str(len(self.server.seen));rid='resp_fixture_'+i;mid='msg_fixture_'+i;t='Local fixture acknowledgement.'
  item={'type':'message','id':mid,'role':'assistant','status':'completed','content':[{'type':'output_text','text':t,'annotations':[]}]};resp={'id':rid,'object':'response','status':'completed','output':[item],'usage':{'input_tokens':4,'output_tokens':3,'total_tokens':7}}
  seq=[('response.created',{'response':{**resp,'status':'in_progress','output':[]}}),('response.output_item.added',{'output_index':0,'item':{**item,'status':'in_progress','content':[]}}),('response.content_part.added',{'item_id':mid,'content_index':0,'output_index':0,'part':{'type':'output_text','text':'','annotations':[]}}),('response.output_text.delta',{'item_id':mid,'content_index':0,'output_index':0,'delta':t}),('response.output_item.done',{'output_index':0,'item':item}),('response.completed',{'response':resp})]
  body=''.join('event: '+k+'\ndata: '+json.dumps({'type':k,'sequence_number':i,**v})+'\n\n' for i,(k,v) in enumerate(seq)).encode();self.send_response(200);self.send_header('Content-Type','text/event-stream');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
def bodytext(v):return json.dumps(v,ensure_ascii=False)
class Codex:
 def __init__(self,p,cwd,server,hookpath):
  self.p=p;self.server=server;self.hookpath=hookpath;self.recent_fragment=None;self.disclosed=False;self.q=queue.Queue();self.id=0;self.notes=[];self.steps=[];self.lastwire=[];self.receiver=False;self.source_ref=None;self.preindex=[]
  def pump():
   try:
    for l in p.stdout:self.q.put(json.loads(l))
   except Exception:pass
   self.q.put(None)
  threading.Thread(target=pump,daemon=True).start()
  self.rpc('initialize',{'clientInfo':{'name':'native-transfer-fixture','title':'Native transfer synthetic client','version':'1'},'capabilities':{'experimentalApi':True,'requestAttestation':False}})
  self.send({'method':'initialized','params':{}})
  self.thread=self.rpc('thread/start',{'cwd':str(cwd),'model':'fixture','modelProvider':'fixture','sandbox':'read-only','approvalPolicy':'never'})['thread']['id']
 def send(self,v):self.p.stdin.write(json.dumps(v,ensure_ascii=False)+'\n');self.p.stdin.flush()
 def get(self,deadline):
  v=self.q.get(timeout=max(.01,deadline-time.monotonic()));require(v is not None,'stock app-server closed')
  if 'method' in v and 'id' in v:raise ValueError('interactive permission/server request unsupported')
  if 'method' in v:self.notes.append(v)
  return v
 def rpc(self,k,v):
  self.id+=1;self.send({'id':self.id,'method':k,'params':v});d=time.monotonic()+25
  while True:
   m=self.get(d)
   if m.get('id')==self.id:require('result' in m,'stock RPC '+k+' failed');return m['result']
 def say(self,text):
  start=len(self.notes);r=len(self.server.seen);tid=self.rpc('turn/start',{'threadId':self.thread,'input':[{'type':'text','text':text,'text_elements':[]}]})['turn']['id'];d=time.monotonic()+30
  while not (done:=[n for n in self.notes[start:] if n.get('method')=='turn/completed' and n['params']['threadId']==self.thread and n['params']['turn']['id']==tid]):self.get(d)
  require(len(done)==1 and done[0]['params']['turn']['status']=='completed','stock turn did not complete');ops=self.notes[start:]
  owner=[e for e in ops if e.get('method')=='item/completed' and e['params'].get('threadId')==self.thread and e['params'].get('turnId')==tid and e['params']['item'].get('type')=='userMessage']
  require(any(any(x.get('type')=='text' and x.get('text')==text for x in o['params']['item'].get('content',[])) for o in owner),'actual Codex owner input missing')
  prev=self.lastwire[0]['input'] if self.lastwire else [];reply,h,fragment=command_receipt(ops,self.thread,tid,self.hookpath,text);self.lastwire=self.server.seen[r:];require(len(self.lastwire)==1,'unexpected number of native local requests')
  if self.receiver or text.startswith('guard transfer '):
   provider_delta(prev,self.lastwire[0],text,fragment,protected=(TEXT,self.source_ref) if self.receiver else None,source_side=not self.receiver)
   if fragment is not None:link_fragment(ops,self.thread,tid,h['id'],fragment)
  if self.receiver and self.source_ref is None:self.preindex.append(self.lastwire[0])
  self.disclosed|=TEXT in bodytext(self.lastwire);self.recent_fragment=fragment
  self.steps.append({'turnHash':H(tid),'hookHash':H(h),'inputHash':H(text),'wireHash':H(self.lastwire[0]),'pendingFragmentHash':H(fragment) if fragment else None});return reply
 def set_ref(self,ref):
  require(self.receiver and self.source_ref is None,'invalid diagnostic reference registration');no_selected(self.preindex,TEXT,ref);self.preindex.clear();self.source_ref=ref
 def command(self,s):
  row=self.say('guard transfer '+s);require(row is not None,'systemMessage/context receipt unavailable');return row
class Dsh:
 def __init__(self,p,box):self.p=p;self.box=box;self.n=0;self.steps=[];self.sid=self.wait(0)['session'];self.lastpack=[];self.disclosed=False;self.receiver=False;self.source_ref=None
 def wait(self,n):
  f=self.box/(str(n)+'.out');t=time.monotonic()+30
  while not f.exists():
   require(self.p.poll() is None,'native DSH exited');require(time.monotonic()<t,'native DSH receipt timeout');time.sleep(.04)
  return json.loads(f.read_bytes())
 def set_ref(self,ref):
  require(self.receiver and self.source_ref is None,'invalid diagnostic reference registration');self.source_ref=ref
 def call(self,k,v,watch=None):
  self.n+=1;tmp=self.box/(str(self.n)+'.tmp');tmp.write_text(json.dumps({'kind':k,'text':v,'wireCheck':watch}));tmp.rename(self.box/(str(self.n)+'.in'));r=self.wait(self.n);require(r.get('session')==self.sid,'native DSH root changed')
  self.steps.append({'inputHash':H(v),'outputHash':H(r),'nativeUserSeq':r.get('seq'),'nativeCommandSeq':r.get('run'),'nativeDoneSeq':r.get('done'),'wireHash':r.get('wireHash')});return r
 def say(self,v,delivery=None):
  # This out-of-band verification input is never passed to the agent or product.
  watch={'ref':self.source_ref,'expectedHash':H(delivery) if delivery is not None else None} if self.receiver else None
  r=self.call('say',v,watch);require(r['wireChecked'] is self.receiver,'missing DSH destination wire check')
  require(isinstance(r.get('wireHash'),str) and re.fullmatch('[a-f0-9]{64}',r['wireHash']),'missing native DSH wire digest')
  self.lastpack=r['modelPackets'];self.disclosed|=r['selectedLiteralInRaw'];return None
 def command(self,v):return self.call('command','/guard transfer '+v)['reply']
def direction(name,c,d,report,checkpoint):
 src,dst=(c,d) if name=='codex-to-dsh' else (d,c);host='codex' if src is c else 'dsh'
 def chk(stage,ok):require(ok,stage);report['checks'].append(stage);checkpoint()
 dst.receiver=True
 c.say(GOAL);d.say(GOAL);chk('two-real-root-inputs',bool(d.steps and c.steps))
 src.say(TEXT);orig=c.steps[-1]['turnHash'] if src is c else d.steps[-1]['nativeUserSeq']
 address=dst.command('here');chk('native-recipient-address',set(address)=={'status','target'} and address['status']=='receiving-address' and re.fullmatch('[a-f0-9]{24}',address['target']));a=address['target']
 listing=src.command('list');picks=[p for p in listing.get('items',[]) if p.get('kind')=='constraint' and p.get('text')==TEXT];chk('single-owner-selected-item',len(picks)==1 and set(listing)=={'status','items','sourceInstance'} and listing['status']=='select-locally' and re.fullmatch('[a-f0-9]{24}',listing['sourceInstance']))
 p=picks[0];sourceproof(p,host);k=p['key'];ref=p['ref'];origin=listing['sourceInstance'];dst.set_ref(ref)
 if src is c:chk('real-source-turn-reference',H(ref.rsplit('#',1)[0])==orig)
 else:chk('real-source-turn-reference',re.fullmatch('n'+str(orig)+r'-[1-9]\d*-[1-9]\d*',ref))
 chk('read-before-offer-blocked',denied(dst.command('read'),'no-source-offer'))
 offer=src.command('offer '+a+' '+k);chk('source-native-offer',set(offer)=={'status','receipt'} and offer['status']=='offered' and re.fullmatch('[0-9a-f]{24}',offer['receipt']));ticket=offer['receipt']
 chk('accept-before-preview-blocked',denied(dst.command('accept '+ticket),'preview-this-version-first'))
 pre=dst.command('preview');chk('preview-exact-not-accepted',reference(pre,'preview-only',origin,ticket,host,p))
 chk('preview-alone-still-blocks-read',denied(dst.command('read'),'not-accepted-or-scope-changed'))
 chk('destination-never-preloaded-selected-body',not dst.disclosed)
 got=dst.command('accept '+ticket);chk('destination-accept-receipt',reference(got,'accepted-reference',origin,ticket,host,p,False))
 read=dst.command('read');chk('native-read-source-version',reference(read,'accepted-reference',origin,ticket,host,p,True))
 if dst is d:
  dst.say('Continue.',delivery=read);pp=dst.lastpack;chk('current-native-dsh-reference',len(pp)==1 and pp[0].startswith(HEADER) and strict_json(pp[0][len(HEADER):])==read)
 else:chk('current-native-codex-read-wire',c.recent_fragment is not None and strict_json(c.recent_fragment[len(HEADER):])==read)
 def empty_continue(stage):
  before=len(dst.steps);dst.say('Continue.')
  chk(stage,len(dst.steps)==before+1 and (dst.lastpack==[] if dst is d else dst.recent_fragment is None))
  step=dst.steps[-1]
  report.setdefault('freshCleanTurns',{})[stage]={'nativeSource':('dsh-stream' if dst is d else 'codex-responses'),'wireSha256':step['wireHash'],'ownerStepSha256':H(step['nativeUserSeq']) if dst is d else step['turnHash']};checkpoint()
 # Explicit re-accept of the same receipt is metadata only and must not deliver source again.
 replay=dst.command('accept '+ticket);chk('same-version-reaccept-not-new-authorization',reference(replay,'accepted-reference',origin,ticket,host,p,True))
 if dst is c:chk('reaccept-produced-no-fragment',c.recent_fragment is None)
 empty_continue('no-replay-forward')
 src.say('Use CSV as the output format.');chk('source-update-invalidates-read',denied(dst.command('read'),'source-changed-revoke-or-reoffer',True))
 chk('old-receipt-invalid',denied(dst.command('accept '+ticket),'source-changed-revoke-or-reoffer',True))
 empty_continue('fresh-destination-turn-after-update-no-body-or-reference')
 rev=src.command('revoke '+a);chk('explicit-revocation-receipt',rev=={'status':'revoked'});chk('read-after-revoke-blocked',denied(dst.command('read'),'revoked'))
 empty_continue('fresh-destination-turn-after-revoke-no-body-or-reference')
 report.update(status='PASS',codexStepDigests=H(c.steps),dshStepDigests=H(d.steps),nativeCodexTurns=len(c.steps),nativeDshOperations=len(d.steps),selectedSourceSha=H(ref),ticketSha=H(ticket));checkpoint()
def mkd(p):p.mkdir(mode=0o700,parents=True,exist_ok=False);return p
def profile(t,src,box,deps):
 prof=t/'profile/profiles/headless'; plug=prof/'node_modules/@local/dsh-context-guard'; peer=plug.with_name('ctx51-native-peer');mkd(peer);s=src/'dsh-plugin';pkg=json.loads((s/'package.json').read_text())
 for f in ['package.json',*pkg['files']]:
  f=Path(f);require(not f.is_absolute() and '..' not in f.parts and (s/f).resolve().is_relative_to(s),'invalid package files')
  q=plug/f;q.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(s/f,q)
 (prof/'node_modules/@deepseek-ai').symlink_to(deps);shutil.copyfile(D/'dsh-peer.mjs',peer/'index.js');shutil.copyfile(D/'peer-proof.mjs',peer/'peer-proof.mjs');(peer/'package.json').write_text(json.dumps({'name':'@local/ctx51-native-peer','private':True,'version':'0.0.0','type':'module','main':'index.js'}))
 (prof/'package.json').write_text(json.dumps({'name':'dsh-profile-headless','private':True,'dependencies':{},'dsh':{'profile':{'bundles':['@deepseek-ai/dsh-base','@deepseek-ai/dsh-headless','@local/dsh-context-guard']}}}))
 for n in ('cordis.yml','cordis.patch.yml'):(prof/n).write_text('[]\n')
 patch=t/'test.patch.yml';patch.write_bytes((src/'tests/compat/dsh-native-smoke/test.patch.yml').read_bytes().replace(b'ctx46-native-smoke',b'ctx51-native-peer'));return patch
@contextlib.contextmanager
def child(args,env,cwd):
 import signal
 p=sp.Popen(args,env=env,cwd=cwd,text=True,encoding='utf8',stdin=sp.PIPE,stdout=sp.PIPE,stderr=sp.DEVNULL,start_new_session=True)
 try:yield p
 finally:
  try:os.killpg(p.pid,signal.SIGTERM);p.wait(4)
  except sp.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait(3)
  except ProcessLookupError:pass
def attempt(t,name,args,r,srv,save):
 t=mkd(t/name);work=mkd(t/'synthetic-ctx51');home=mkd(t/'home');ch=mkd(t/'cx');tmp=mkd(t/'tmp');xdg=mkd(t/'run');box=mkd(t/'box');deps=D/'deps/node_modules/@deepseek-ai'
 require(xdg.stat().st_uid==os.getuid() and (xdg.stat().st_mode&0o777)==0o700,'unsafe IPC parent');require(len(str(xdg))<80,'IPC path too long')
 node=shutil.which('node');env={'PATH':str(Path(node).parent)+':/usr/bin:/bin','TMPDIR':str(tmp),'HOME':str(home),'CODEX_HOME':str(ch),'XDG_RUNTIME_DIR':str(xdg),'XDG_CONFIG_HOME':str(t/'cfg'),'XDG_DATA_HOME':str(t/'dat'),'XDG_CACHE_HOME':str(t/'cache'),'DSH_HOME':str(t/'profile'),'CTX51_BOX':str(box),'CTX51_DSH_ROLE':'receiver' if name=='codex-to-dsh' else 'source','DSH_PERMISSION_MODE':'read-only','CTX_GUARD_TRANSFER_DIR':str(t/'exchange'),'CTX_GUARD_SOURCE_DIR':str(t/'witness'),'CTX_GUARD_STATE_DIR':str(t/'ctx-state'),'GIT_CONFIG_NOSYSTEM':'1','NO_COLOR':'1','TERM':'dumb','LANG':'C.UTF-8'}
 def setup(st,cmd):
  r['stage']=st;save();ret=sp.run(cmd,cwd=work,env=env,stdout=sp.DEVNULL,stderr=sp.DEVNULL,timeout=45);require(ret.returncode==0,st)
 setup('synthetic-git',['git','init','-q','-b','main',str(work)])
 cfg='''model = "fixture"
model_provider = "fixture"
sandbox_mode = "read-only"
approval_policy = "never"
check_for_update_on_startup = false
[model_providers.fixture]
name = "Local synthetic stream"
base_url = "http://127.0.0.1:PORT/v1"
wire_api = "responses"
requires_openai_auth = false
request_max_retries = 0
stream_max_retries = 0
stream_idle_timeout_ms = 10000
[analytics]
enabled = false
[feedback]
enabled = false
'''
 (ch/'config.toml').write_text(cfg.replace('PORT',str(srv.server_port)));market=t/'market'
 setup('build-production-marketplace',[sys.executable,'-B',str(args.repo/'scripts/build_codex_plugin.py'),'--output',str(market)])
 setup('native-marketplace-add',[args.codex,'plugin','marketplace','add',str(market),'--json']);r['stage']='native-plugin-install';save()
 installed=json.loads(sp.check_output([args.codex,'plugin','add','ctx-guard@context-sentinel-local','--json'],cwd=work,env=env,stderr=sp.DEVNULL,timeout=35));root=ch/'plugins/cache/context-sentinel-local/ctx-guard/0.2.0'
 require(installed['pluginId']=='ctx-guard@context-sentinel-local' and installed['version']=='0.2.0' and Path(installed['installedPath'])==root.resolve()==root,'wrong installed plugin path/version')
 def blobset(q):
  require(not any(f.is_symlink() for f in q.rglob('*')),'untrusted installed link')
  return {str(f.relative_to(q)):H(f.read_bytes()) for f in q.rglob('*') if f.is_file()}
 pinned=blobset(market/'ctx-guard');require(pinned and blobset(root)==pinned,'installed package differs from source build')
 hookpath=root/'hooks/hooks.json';require(hookpath.is_file(),'installed hook manifest missing')
 patch=profile(t,args.repo,box,deps);r['stage']='native-root-start';save()
 with child([node,str(deps/'dsh/lib/bin.js'),'--profile','headless','--patch',str(patch)],env,work) as dp,child([args.codex,'app-server','--listen','stdio://'],env,work) as cp:
  # Drain DSH screen logging locally: its controller RPC is separate from stdout.
  threading.Thread(target=lambda:list(iter(dp.stdout.readline,'')),daemon=True).start()
  d=Dsh(dp,box);c=Codex(cp,work,srv,hookpath);r['stage']='native-consent-sequence';save();direction(name,c,d,r,save);require(blobset(root)==pinned,'installed plugin changed during run')
def main(args):
 require(sys.flags.optimize==0,'do not run with asserts disabled');args.repo=args.repo.resolve();os.umask(0o077)
 res={'source':REV,'scope':'synthetic root control, not human identity or model efficacy','remoteProviderCalls':None,'compaction':'NOT_RUN (separate lifecycle gate)','routes':{k:{'status':'NOT_RUN','checks':[]} for k in ('codex-to-dsh','dsh-to-codex')}}
 def save():args.receipt.write_text(json.dumps(res,separators=(',',':'))+'\n')
 save()
 require(os.getuid()!=0 and set(os.listdir('/sys/class/net'))=={'lo'},'require nonroot and pre-provisioned loopback-only host')
 require(sp.check_output(['git','-C',str(args.repo),'rev-parse','HEAD'],text=True).strip()==REV and not sp.check_output(['git','-C',str(args.repo),'status','--porcelain','--untracked-files=no']),'wrong/modified source checkout')
 require(sp.check_output(['node','--version'],text=True).strip()=='v24.24.0','wrong Node')
 require(H((D/'deps/node_modules/@deepseek-ai/dsh/lib/bin.js').read_bytes())=='36f86742e0c3cc1c3b2dbaa6582ee00b0c37bc4f5a190f7531b5303bf3efb6d9','wrong DSH CLI')
 with tempfile.TemporaryDirectory(prefix='xh-',dir='/tmp') as base:
  p=Path(base);pock=str(p/'probe.sock')
  with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as s,socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as c:
   s.bind(pock);s.listen(1);c.connect(pock)
   with s.accept()[0] as peer:peer.sendall(b'ok');require(c.recv(2)==b'ok','native IPC preflight')
  server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Local);server.seen=[];threading.Thread(target=server.serve_forever,daemon=True).start()
  try:
   for k,r in res['routes'].items():
    n=len(server.seen)
    try:attempt(p,k,args,r,server,save)
    except Exception as e:
     # No stdout/stderr, raw body, local paths, IDs, or credentials enter CI artifacts.
     r.update(status='INCOMPLETE',failure=type(e).__name__,failedCheck=(str(e)[:100] if isinstance(e,ValueError) and re.fullmatch(r'[a-zA-Z0-9 _/.-]{1,100}',str(e)) else 'see stage and last passed check'))
    r['localCodexFixtureCalls']=len(server.seen)-n;res['remoteProviderCalls']=0;save()
  finally:server.shutdown();server.server_close()
 return int(any(r['status']!='PASS' for r in res['routes'].values()))
if __name__=='__main__':
 a=argparse.ArgumentParser();a.add_argument('--repo',required=True,type=Path);a.add_argument('--codex',required=True);a.add_argument('--receipt',required=True,type=Path);sys.exit(main(a.parse_args()))
