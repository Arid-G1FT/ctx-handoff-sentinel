"""Acquisition only; discover precisely pinned public platform alias; no fallback or execution."""
import base64,hashlib,io,json,os,re,shutil,sys,tarfile,urllib.parse as u,urllib.request as h
from pathlib import Path
HERE=Path(__file__).resolve().parent
V='0.172.0-alpha.2'; REG='registry.npmjs.org'
BIN={'codex':'b8c20a7af7f4608bd02dea61981fa42de10e49101ae19bfa9bff1ed6bc400ec0','codex-exec-server':'7d6feec137d346f23c80de7b663b41c11a8bdd55ee2ad92d7376b48740e5e34e','codex-code-mode-host':'9e405bebceecda7cbcdebd5aa42e32528216344eb5cf1dca32adcafba0d64930'}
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
 out=dest/'native';out.mkdir(); hashes={};bins={}
 with tarfile.open(fileobj=io.BytesIO(b),mode='r:gz') as ar:
  members=ar.getmembers();require(len(members)<4000 and sum(max(0,x.size) for x in members)<1_500_000_000,'unbounded package')
  for x in members:
   require(x.isdir() or x.isfile(),'unsupported distribution link');pth=Path(x.name);require(not pth.is_absolute() and '..' not in pth.parts,'archive path')
   if not x.isfile():continue
   target=out/pth;target.parent.mkdir(parents=True,exist_ok=True)
   with target.open('xb') as f:shutil.copyfileobj(ar.extractfile(x),f)
   if x.mode & 0o111:target.chmod(0o755)
   if target.name in BIN:
    hsh=hashlib.file_digest(target.open('rb'),'sha256').hexdigest();require(hsh==BIN[target.name] and target.name not in bins,'native binary digest mismatch');bins[target.name]=str(target);hashes[target.name]=hsh
 require(set(bins)==set(BIN),'published layout binary parity unknown; stop without substituting vendor binary')
 (dest/'binary').write_text(bins['codex']);(dest/'supply.json').write_text(json.dumps({'package':'@openai/codex','version':V,'linuxTar':hashlib.sha256(b).hexdigest(),'native':hashes,'dshLock':hashlib.sha256(lock).hexdigest()}))
if __name__=='__main__':run(Path(sys.argv[1]).resolve())
