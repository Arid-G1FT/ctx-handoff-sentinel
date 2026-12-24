import unittest
from boundary import attest,validate_native,expected_checks,FRESH,DIGESTS
class Boundary(unittest.TestCase):
    def data(self):
        return [1001,1001,'net:[11]','mnt:[12]','net:[13]','mnt:[14]',{**dict.fromkeys(('CapInh','CapPrm','CapEff','CapBnd','CapAmb'),'000000000'),'NoNewPrivs':'1'},{'PATH':'/bin','HOME':'/fixture','PYTHONDONTWRITEBYTECODE':'1','PYTHONNOUSERSITE':'1'},['lo'],['lo']]
    def test_only_private_unprivileged(self): self.assertTrue(attest(*self.data())['onlyLoopback'])
    def test_wrong_uid(self):
        for v in (0,1002):
            a=self.data();a[0]=v
            with self.assertRaises(ValueError):attest(*a)
    def test_same_namespace(self):
        for i,j in ((4,2),(5,3)):
            a=self.data();a[i]=a[j]
            with self.assertRaises(ValueError):attest(*a)
    def test_interface_and_sysfs(self):
        for i in (8,9):
            a=self.data();a[i]=['lo','eth0']
            with self.assertRaises(ValueError):attest(*a)
    def test_caps_false_or_unknown(self):
        for k in ('CapInh','CapPrm','CapEff','CapBnd','CapAmb','NoNewPrivs'):
            for v in ('ab',None):
                a=self.data()
                if v is None:del a[6][k]
                else:a[6][k]=v
                with self.assertRaises(ValueError):attest(*a)
    def test_no_environment_credentials(self):
        for k in ('OPENAI_API_KEY','GITHUB_TOKEN','HTTP_PROXY','SSH_AUTH_SOCK','NPM_TOKEN','DSH_HOME'):
            a=self.data();a[7][k]='synthetic'
            with self.assertRaises(ValueError):attest(*a)
    def incomplete(self):
        return {'source':'b2385e691701074bea1022b5c0dedf371ddc30fe','scope':'synthetic root control, not human identity or model efficacy','remoteProviderCalls':0,'compaction':'NOT_RUN (separate lifecycle gate)','routes':{'codex-to-dsh':{'status':'INCOMPLETE','checks':['two-real-root-inputs'],'stage':'native-consent-sequence'},'dsh-to-codex':{'status':'INCOMPLETE','checks':[],'failure':'ValueError','failedCheck':'see stage and last passed check'}}}
    def complete(self):
        # Independent expectations: do not import COUNTS from production checker.
        counts={'codex-to-dsh':(6,16),'dsh-to-codex':(15,6)}
        prefix=['two-real-root-inputs','native-recipient-address','single-owner-selected-item','real-source-turn-reference','read-before-offer-blocked','source-native-offer','accept-before-preview-blocked','preview-exact-not-accepted','preview-alone-still-blocks-read','destination-never-preloaded-selected-body','destination-accept-receipt','native-read-source-version']
        suffix=['same-version-reaccept-not-new-authorization','no-replay-forward','source-update-invalidates-read','old-receipt-invalid','fresh-destination-turn-after-update-no-body-or-reference','explicit-revocation-receipt','read-after-revoke-blocked','fresh-destination-turn-after-revoke-no-body-or-reference']
        fresh=['no-replay-forward','fresh-destination-turn-after-update-no-body-or-reference','fresh-destination-turn-after-revoke-no-body-or-reference']
        dg=lambda i:format(i,'064x');routes={}
        for name,(cx,ds) in counts.items():
            middle=['current-native-dsh-reference'] if name=='codex-to-dsh' else ['current-native-codex-read-wire']
            end=suffix if name=='codex-to-dsh' else suffix[:1]+['reaccept-produced-no-fragment']+suffix[1:]
            routes[name]={'status':'PASS','checks':prefix+middle+end,'stage':'native-consent-sequence','nativeCodexTurns':cx,'localCodexFixtureCalls':cx,'nativeDshOperations':ds,**{k:dg(i+10) for i,k in enumerate(DIGESTS)},'freshCleanTurns':{k:{'nativeSource':'dsh-stream' if name=='codex-to-dsh' else 'codex-responses','wireSha256':dg(i+1),'ownerStepSha256':dg(i+4)} for i,k in enumerate(fresh)}}
        return {**self.incomplete(),'routes':routes}
    def test_exact_bounded_native_receipt(self):
        o=self.incomplete();self.assertEqual(validate_native(o),o)
        for k,v in (('token','secret'),('failedCheck','line\nraw'),('selectedSourceSha','literal')):
            bad=self.incomplete();bad['routes']['codex-to-dsh'][k]=v
            with self.assertRaises(ValueError):validate_native(bad)
    def test_incomplete_check_prefix_not_arbitrary_or_reordered(self):
        for seq in (['synthetic-sensitive-check'],['source-native-offer'],['two-real-root-inputs','single-owner-selected-item'],['two-real-root-inputs','two-real-root-inputs'],expected_checks('codex-to-dsh')+['extra']):
            o=self.incomplete();o['routes']['codex-to-dsh']['checks']=seq
            with self.assertRaises(ValueError):validate_native(o)
    def test_incomplete_failure_names_are_sanitized_not_reflected(self):
        o=self.incomplete();r=o['routes']['codex-to-dsh'];r.update(failure='PrivateSyntheticFilename',failedCheck='sensitive-lower-case-synthetic')
        v=validate_native(o);self.assertEqual(v['routes']['codex-to-dsh']['failure'],'OtherFailure');self.assertEqual(v['routes']['codex-to-dsh']['failedCheck'],'see stage and last passed check')
        self.assertEqual(r['failure'],'PrivateSyntheticFilename')
        self.assertNotIn('PrivateSyntheticFilename',str(v));self.assertNotIn('sensitive-lower-case-synthetic',str(v))
    def test_no_boolean_or_other_nonzero_remote_count(self):
        for n in (False,True,0.0,'0',1,-1):
            for o in (self.incomplete(),self.complete()):
                o['remoteProviderCalls']=n
                with self.assertRaises(ValueError):validate_native(o)
    def test_pass_requires_complete_exact_direction_evidence(self):
        from copy import deepcopy
        o=self.complete();self.assertEqual(validate_native(o),o)
        for name in ('codex-to-dsh','dsh-to-codex'):
            for mutate in (lambda r:r['checks'].pop(),lambda r:r.pop('nativeCodexTurns'),lambda r:r['freshCleanTurns'].pop('no-replay-forward'),lambda r:r.update(localCodexFixtureCalls=1),lambda r:r.pop('ticketSha'),lambda r:r.update(nativeCodexTurns=1,localCodexFixtureCalls=1,nativeDshOperations=1),lambda r:r.update(nativeCodexTurns=True),lambda r:r.update(nativeDshOperations=[16]),lambda r:r.update(unexpected='secret')):
                bad=deepcopy(o);mutate(bad['routes'][name])
                with self.assertRaises(ValueError):validate_native(bad)
        bad=deepcopy(o);bad['remoteProviderCalls']=None
        with self.assertRaises(ValueError):validate_native(bad)
    def test_distinct_three_owner_and_wire_digests(self):
        from copy import deepcopy
        o=self.complete()
        for name in ('codex-to-dsh','dsh-to-codex'):
            for key in ('wireSha256','ownerStepSha256'):
                bad=deepcopy(o)
                for value in bad['routes'][name]['freshCleanTurns'].values():value[key]='a'*64
                with self.assertRaises(ValueError):validate_native(bad)
            bad=deepcopy(o)
            for value in bad['routes'][name]['freshCleanTurns'].values():value['ownerStepSha256']=value['wireSha256']
            with self.assertRaises(ValueError):validate_native(bad)
    def test_unobserved_fresh_keys_and_nested_extra_fields_rejected(self):
        o=self.incomplete();o['routes']['codex-to-dsh']['freshCleanTurns']=self.complete()['routes']['codex-to-dsh']['freshCleanTurns']
        with self.assertRaises(ValueError):validate_native(o)
        for name in ('codex-to-dsh','dsh-to-codex'):
            o=self.complete();f=o['routes'][name]['freshCleanTurns']['no-replay-forward'];f['extra']='secret'
            with self.assertRaises(ValueError):validate_native(o)
            o=self.complete();o['routes'][name]['freshCleanTurns']['no-replay-forward']['nativeSource']='unexpected'
            with self.assertRaises(ValueError):validate_native(o)
if __name__=='__main__':unittest.main(verbosity=2)
