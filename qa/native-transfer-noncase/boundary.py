'''Fail-closed proof of the public fixture's private nonroot process boundary; no external probes.'''
import json,os,re,socket,subprocess,sys,tempfile
from pathlib import Path
from proof import strict_json
REV='b2385e691701074bea1022b5c0dedf371ddc30fe'
SCOPE='public-native-noncase-only'
ENV_KEYS={'PATH','HOME','PYTHONDONTWRITEBYTECODE','PYTHONNOUSERSITE'}
CAPS=('CapInh','CapPrm','CapEff','CapBnd','CapAmb')
def require(ok,why):
    if not ok: raise ValueError(why)
def attest(uid, expected_uid, host_net, host_mnt, net, mnt, status, environ, ifnames, sysfs):
    require(type(uid) is int and uid==expected_uid and uid>0,'not-original-nonroot')
    require(re.fullmatch(r'net:\[[0-9]+\]',net) and re.fullmatch(r'net:\[[0-9]+\]',host_net) and net!=host_net,'network-not-private')
    require(re.fullmatch(r'mnt:\[[0-9]+\]',mnt) and re.fullmatch(r'mnt:\[[0-9]+\]',host_mnt) and mnt!=host_mnt,'mount-not-private')
    require(set(ifnames)=={'lo'} and set(sysfs)=={'lo'},'non-loopback-interface')
    require(all(re.fullmatch(r'0+',status.get(k,'')) for k in CAPS),'capabilities-not-dropped')
    require(status.get('NoNewPrivs')=='1','new-privileges-not-disabled')
    require(set(environ)==ENV_KEYS and environ.get('PYTHONDONTWRITEBYTECODE')=='1' and environ.get('PYTHONNOUSERSITE')=='1','unexpected-inherited-environment')
    return {'sameNonrootUid':True,'privateNetworkNamespace':True,'privateMountNamespace':True,'onlyLoopback':True,'capabilitiesDropped':True,'noNewPrivileges':True,'cleanEnvironment':True}
CHECK_PREFIX=['two-real-root-inputs','native-recipient-address','single-owner-selected-item','real-source-turn-reference','read-before-offer-blocked','source-native-offer','accept-before-preview-blocked','preview-exact-not-accepted','preview-alone-still-blocks-read','destination-never-preloaded-selected-body','destination-accept-receipt','native-read-source-version']
CHECK_SUFFIX=['no-replay-forward','source-update-invalidates-read','old-receipt-invalid','fresh-destination-turn-after-update-no-body-or-reference','explicit-revocation-receipt','read-after-revoke-blocked','fresh-destination-turn-after-revoke-no-body-or-reference']
FRESH={'no-replay-forward','fresh-destination-turn-after-update-no-body-or-reference','fresh-destination-turn-after-revoke-no-body-or-reference'}
DIGESTS=('codexStepDigests','dshStepDigests','selectedSourceSha','ticketSha')
def expected_checks(direction):
    if direction=='codex-to-dsh': return CHECK_PREFIX+['current-native-dsh-reference','same-version-reaccept-not-new-authorization']+CHECK_SUFFIX
    if direction=='dsh-to-codex': return CHECK_PREFIX+['current-native-codex-read-wire','same-version-reaccept-not-new-authorization','reaccept-produced-no-fragment']+CHECK_SUFFIX
    raise ValueError('unsupported-direction')
# Frozen native.py direction() accounting: source goal+selected+list+offer+update+
# revoke = 6; receiving Codex 15 or receiving DSH 16 (extra initial Continue).
COUNTS={'codex-to-dsh':(6,16),'dsh-to-codex':(15,6)}
STAGES={'synthetic-git','build-production-marketplace','native-marketplace-add','native-plugin-install','native-root-start','native-consent-sequence'}
FAILURES={'ValueError','AssertionError','TypeError','KeyError','AttributeError','RuntimeError','TimeoutError','TimeoutExpired','CalledProcessError','FileNotFoundError','PermissionError','OSError','JSONDecodeError','BrokenPipeError','ConnectionResetError','EOFError','Empty','UnicodeDecodeError','OverflowError','MemoryError','ChildProcessError','ProcessLookupError','FileExistsError','NotADirectoryError','IsADirectoryError'}
FALLBACK='see stage and last passed check'
def failure_class(value):
    require(type(value) is str and 0<len(value)<=100,'invalid-native-failure')
    return value if value in FAILURES else 'OtherFailure'
def validate_native(o):
    require(type(o) is dict and set(o)=={'source','scope','remoteProviderCalls','compaction','routes'},'unexpected-native-receipt')
    require(o['source']==REV and o['scope']=='synthetic root control, not human identity or model efficacy','wrong-native-scope')
    remote=o['remoteProviderCalls'];zero=type(remote) is int and remote==0
    require((remote is None or zero) and o['compaction']=='NOT_RUN (separate lifecycle gate)','wrong-native-call-scope')
    require(type(o['routes']) is dict and set(o['routes'])==set(COUNTS),'wrong-native-routes')
    allowed={'status','checks','stage','failure','failedCheck','localCodexFixtureCalls','codexStepDigests','dshStepDigests','nativeCodexTurns','nativeDshOperations','selectedSourceSha','ticketSha','freshCleanTurns'}
    clean_routes={}
    for name,original in o['routes'].items():
        require(type(original) is dict and {'status','checks'}<=set(original)<=allowed,'invalid-route-receipt')
        r=dict(original);status=r['status'];checks=r['checks'];expected=expected_checks(name);cx,ds=COUNTS[name]
        require(type(status) is str and status in {'NOT_RUN','INCOMPLETE','PASS'},'invalid-route-status')
        require(type(checks) is list and len(checks)<=len(expected) and checks==expected[:len(checks)],'invalid-check-prefix')
        if 'stage' in r:require(type(r['stage']) is str and r['stage'] in STAGES,'unknown-native-stage')
        if checks:require(r.get('stage')=='native-consent-sequence','checks-outside-native-sequence')
        if 'failure' in r or 'failedCheck' in r:require(status=='INCOMPLETE','failure-on-nonfailed-route')
        if 'failure' in r:r['failure']=failure_class(r['failure'])
        if 'failedCheck' in r:
            msg=r['failedCheck']
            require(type(msg) is str and re.fullmatch(r'[A-Za-z0-9 _/.-]{1,100}',msg),'invalid-native-failure')
            r['failedCheck']=msg if msg in set(expected)|STAGES else FALLBACK
        for k in DIGESTS:
            if k in r:require(type(r[k]) is str and re.fullmatch('[0-9a-f]{64}',r[k]),'invalid-native-digest')
        if 'localCodexFixtureCalls' in r:require(type(r['localCodexFixtureCalls']) is int and 0<=r['localCodexFixtureCalls']<=100,'invalid-native-count')
        for k,num in (('nativeCodexTurns',cx),('nativeDshOperations',ds)):
            if k in r:require(type(r[k]) is int and r[k]==num and checks==expected,'invalid-declared-native-count')
        f=r.get('freshCleanTurns',{})
        require(type(f) is dict and set(f)<=FRESH and set(f)<=set(checks),'unknown-or-unobserved-fresh-turn')
        wire=[];owner=[];safe_f={};native_source='dsh-stream' if name=='codex-to-dsh' else 'codex-responses'
        for key,item in f.items():
            require(type(item) is dict and set(item)=={'nativeSource','wireSha256','ownerStepSha256'} and item['nativeSource']==native_source and all(type(item[k]) is str and re.fullmatch('[0-9a-f]{64}',item[k]) for k in ('wireSha256','ownerStepSha256')),'invalid-fresh-digest')
            wire.append(item['wireSha256']);owner.append(item['ownerStepSha256']);safe_f[key]=dict(item)
        require(len(set(wire+owner))==2*len(f),'reused-fresh-receipt-digest')
        if 'freshCleanTurns' in r:r['freshCleanTurns']=safe_f
        if status=='PASS':
            require(zero and r.get('stage')=='native-consent-sequence' and checks==expected,'incomplete-pass-criteria')
            require(all(k in r for k in DIGESTS) and len({r[k] for k in DIGESTS})==len(DIGESTS) and set(f)==FRESH,'incomplete-pass-receipts')
            require(type(r.get('nativeCodexTurns')) is int and r['nativeCodexTurns']==cx and type(r.get('localCodexFixtureCalls')) is int and r['localCodexFixtureCalls']==cx and type(r.get('nativeDshOperations')) is int and r['nativeDshOperations']==ds,'incomplete-pass-counts')
        clean_routes[name]=r
    return {**o,'routes':clean_routes}
def main():
    uid,host_net,host_mnt,repo,codex,receipt=sys.argv[1:]
    out=Path(receipt);result={'scope':SCOPE,'status':'NOT_RUN','stage':'unprivileged-namespace-preflight','formalLWFArms':0}
    def save():out.write_text(json.dumps(result,separators=(',',':'))+'\n',encoding='utf8')
    try:
        st=dict((k.strip(),v.strip()) for line in Path('/proc/self/status').read_text().splitlines() if ':' in line for k,v in [line.split(':',1)])
        result['runtimeBoundary']=attest(os.getuid(),int(uid),host_net,host_mnt,os.readlink('/proc/self/ns/net'),os.readlink('/proc/self/ns/mnt'),st,os.environ,[n for i,n in socket.if_nameindex()],os.listdir('/sys/class/net'))
        result['stage']='native-runtime';save()
        with tempfile.TemporaryDirectory(prefix='public-native-receipt-',dir='/tmp') as n:
            raw=Path(n)/'native.json'
            # stdout/stderr are intentionally not forwarded; only bounded digest/count receipt leaves tmpfs.
            q=subprocess.run([sys.executable,'-B',str(Path(__file__).with_name('native.py')),'--repo',repo,'--codex',codex,'--receipt',str(raw)],capture_output=True,timeout=450,check=False)
            require(raw.is_file() and not raw.is_symlink() and raw.stat().st_size<=65536,'unbounded-or-missing-native-receipt')
            result['nativeResult']=validate_native(strict_json(raw.read_bytes().decode('utf8')))
            result['status']='PASS_PUBLIC_NONCASE' if q.returncode==0 and all(v['status']=='PASS' for v in result['nativeResult']['routes'].values()) else 'INCOMPLETE'
            result['stage']='complete';save()
            return 0 if result['status']=='PASS_PUBLIC_NONCASE' else 1
    except Exception as e:
        result['status']='INCOMPLETE';result['failureClass']=failure_class(type(e).__name__)
        save();return 1
if __name__=='__main__':sys.exit(main())
