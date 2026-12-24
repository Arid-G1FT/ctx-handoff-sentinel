"""Acquisition only; discover precisely pinned public platform alias; no fallback or execution."""
import base64,hashlib,io,json,os,re,shutil,sys,tarfile,urllib.parse as u,urllib.request as h
from pathlib import Path
HERE=Path(__file__).resolve().parent
V='0.172.0-alpha.2'; REG='registry.npmjs.org'
BIN={'codex':'b8c20a7af7f4608bd02dea61981fa42de10e49101ae19bfa9bff1ed6bc400ec0','codex-exec-server':'7d6feec137d346f23c80de7b663b41c11a8bdd55ee2ad92d7376b48740e5e34e','codex-code-mode-host':'9e405bebceecda7cbcdebd5aa42e32528216344eb5cf1dca32adcafba0d64930'}
# Official tagged npm publisher omits the standalone exec-server (same function
# lives in the entrypoint); retain all standalone hashes without accepting it.
NPM_BIN_DIR=Path('package/vendor/x86_64-unknown-linux-musl/bin')
NPM_REQUIRED={n:BIN[n] for n in ('codex','codex-code-mode-host')}
NPM_LAYOUT={NPM_BIN_DIR/n:n for n in NPM_REQUIRED}
NPM_EXEC_RESOURCES={NPM_BIN_DIR.parent/'codex-path/rg',NPM_BIN_DIR.parent/'codex-resources/bwrap'}
def require(pred,reason):
 if not pred:raise ValueError(reason)
class NoRedirect(h.HTTPRedirectHandler):
 def redirect_request(self,req,fp,code,msg,headers,newurl):
  raise ValueError('registry redirect refused')
def get(url,maxsize):
 p=u.urlsplit(url);require(p.scheme=='https' and p.netloc==REG and p.path.startswith('/') and not p.query and not p.fragment,'non-registry package')
 # No proxy from ambient environment; reject all redirects before urllib follows them.
 opener=h.build_opener(h.ProxyHandler({}),NoRedirect())
 with opener.open(url,timeout=60) as r:
  require(r.geturl()==url,'redirect not supported')
  b=r.read(maxsize+1);require(len(b)<=maxsize,'oversize release');return b
def meta(n,v):
 m=json.loads(get('https://'+REG+'/'+u.quote(n,safe='@')+'/'+u.quote(v,safe='.'),2_000_000))
 require(m['name']==n and m['version']==v,'package version mismatch');return m
def run(dest):
 root=HERE/'deps';lock=(root/'package-lock.json').read_bytes();require(hashlib.sha256(lock).hexdigest()=='a3782653d70193c3925b98640e4ef91d6bf506bfbf7a2cabc254d8449aee2277','DSH lock mismatch')
 for k,r in json.loads(lock)['packages'].items():
  if k: require(r['resolved'].startswith('https://registry.npmjs.org/') and re.fullmatch(r'sha512-[A-Za-z0-9+/]+=*',r['integrity']),'dependency provenance')
 m=meta('@openai/codex',V);alias=(m.get('optionalDependencies') or {}).get('@openai/codex-linux-x64','');expected=V+'-linux-x64'
 require(alias=='npm:@openai/codex@'+expected,'no exact supported Linux x64 publisher alias; BLOCK')
 require(m['dist']['integrity']=='sha512-FCofgM0GJgVCm+FMJ/1oku+vHrbpxD9LZlDrws/GYZw1e+cn1yj0jfAJztBZtLHDhaZmsA/QCWrOq2A8HYdfQQ==','wrapper release mismatch')
 d=meta('@openai/codex',expected)['dist'];require(d['integrity']=='sha512-0egaEUVD25XPkHP2DdeHtL7iXxjQIHmiT3SbY0SlhUgac77ydX2N+75L08F0DGGzRhWXdn457uHYlZxvSSkupw==','linux release mismatch');b=get(d['tarball'],200_000_000);require(d['integrity']=='sha512-'+base64.b64encode(hashlib.sha512(b).digest()).decode(),'platform distribution integrity')
 bins,hashes=extract_npm(b,dest/'native')
 (dest/'binary').write_text(bins['codex']);(dest/'supply.json').write_text(json.dumps({'package':'@openai/codex','version':V,'linuxTar':hashlib.sha256(b).hexdigest(),'native':hashes,'dshLock':hashlib.sha256(lock).hexdigest()}))
# Bounded public publisher-member inventory only. Never emit raw archive paths
# outside the exact vendor prefix / known package root files or names with
# control/markup characters.
def rejected_member(ar,x,pth):
 name=str(pth)
 safe=(name==x.name and len(name)<=240 and (NPM_BIN_DIR.parent in pth.parents or name in ('package/package.json','package/README.md','package/LICENSE'))
       and all(re.fullmatch(r'[A-Za-z0-9_.+-]+',part) for part in pth.parts))
 with ar.extractfile(x) as f:digest=hashlib.file_digest(f,'sha256').hexdigest()
 return {'path':name if safe else '[redacted]','type':'file','mode':format(x.mode & 0o7777,'04o'),'sha256':digest}
def extract_npm(b,out):
 out.mkdir(); hashes={};bins={};unexpected=0;rejected=[]
 with tarfile.open(fileobj=io.BytesIO(b),mode='r:gz') as ar:
  members=ar.getmembers();require(len(members)<4000 and sum(max(0,x.size) for x in members)<1_500_000_000,'unbounded package')
  for x in members:
   require(x.isdir() or x.isfile(),'unsupported distribution link');pth=Path(x.name);require(not pth.is_absolute() and '..' not in pth.parts,'archive path')
   if not x.isfile():continue
   # No unexpected files in the entrypoint bin directory, and no renamed /
   # duplicate known Codex binaries elsewhere. rg and bwrap are separate
   # official resource files covered by the pinned full tarball SRI.
   if pth in NPM_LAYOUT:
    n=NPM_LAYOUT[pth];require(n not in bins,'duplicate native binary')
    require(bool(x.mode & 0o111),'native binary not executable')
   else:
    n=None
    if NPM_BIN_DIR in pth.parents or pth.name in BIN or (x.mode & 0o111 and pth not in NPM_EXEC_RESOURCES):
     unexpected+=1
     if len(rejected)<128:rejected.append(rejected_member(ar,x,pth))
     continue
   target=out/pth;target.parent.mkdir(parents=True,exist_ok=True)
   with target.open('xb') as f:shutil.copyfileobj(ar.extractfile(x),f)
   if x.mode & 0o111:target.chmod(0o755)
   if n:
    with target.open('rb') as f:hsh=hashlib.file_digest(f,'sha256').hexdigest()
    hashes[n]=hsh;bins[n]=str(target)
 # Fixed, bounded diagnostic: only validated public member paths and digests, no contents.
 print(json.dumps({'package':'@openai/codex','version':V+'-linux-x64','expected':{n:{'path':str(NPM_BIN_DIR/n),'sha256':h} for n,h in NPM_REQUIRED.items()},'present':hashes,'unexpectedBinaryCount':unexpected,'rejectedMembers':rejected,'rejectedMembersTruncated':unexpected>len(rejected)}),flush=True)
 require(not unexpected,'unexpected native binary in pinned npm layout')
 require(set(bins)==set(NPM_REQUIRED),'published npm two-binary layout missing')
 require(hashes==NPM_REQUIRED,'native binary digest mismatch')
 return bins,hashes
if __name__=='__main__':run(Path(sys.argv[1]).resolve())
