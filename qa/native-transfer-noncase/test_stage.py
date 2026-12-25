import unittest,io,tarfile,hashlib,tempfile,json,contextlib
from pathlib import Path
from unittest.mock import Mock,patch
from email.message import Message
import stage
class RegistryTransport(unittest.TestCase):
 def test_redirect_rejected_before_followup_even_same_origin(self):
  for target in ('https://example.invalid/fixture','https://registry.npmjs.org/other'):
   handler=stage.NoRedirect();parent=Mock();parent.open.side_effect=AssertionError('redirect follow forbidden');handler.add_parent(parent)
   headers=Message();headers['Location']=target
   with self.assertRaisesRegex(ValueError,'registry redirect refused'):
    handler.http_error_302(stage.h.Request('https://registry.npmjs.org/fixture'),io.BytesIO(b''),302,'Found',headers)
   parent.open.assert_not_called()
 def test_non_registry_rejected_before_opener(self):
  with patch.object(stage.h,'build_opener') as build:
   for url in ('http://registry.npmjs.org/fixture','https://other.invalid/fixture','https://registry.npmjs.org@other.invalid/fixture','https://registry.npmjs.org:443/fixture','https://registry.npmjs.org/fixture?q=secret','https://registry.npmjs.org/fixture#fragment'):
    with self.assertRaises(ValueError):stage.get(url,10)
   build.assert_not_called()
 def test_exact_public_registry_opener_has_no_proxy_or_redirect(self):
  url='https://registry.npmjs.org/fixture'
  response=Mock();response.__enter__=Mock(return_value=response);response.__exit__=Mock(return_value=False);response.geturl.return_value=url;response.read.return_value=b'ok'
  opener=Mock();opener.open.return_value=response
  with patch.object(stage.h,'build_opener',return_value=opener) as build,patch.object(stage.h,'urlopen',side_effect=AssertionError('default redirect opener forbidden')):
   self.assertEqual(stage.get(url,2),b'ok')
   proxy,redirect=build.call_args.args;self.assertIsInstance(proxy,stage.h.ProxyHandler);self.assertEqual(proxy.proxies,{})
   self.assertIsInstance(redirect,stage.NoRedirect);opener.open.assert_called_once_with(url,timeout=60)
   response.geturl.return_value='https://example.invalid/fixture'
   with self.assertRaises(ValueError):stage.get(url,2)
   response.geturl.return_value=url;response.read.return_value=b'over'
   with self.assertRaises(ValueError):stage.get(url,2)
class PublisherLayout(unittest.TestCase):
 # Synthetic inert bytes verify layout/digest controls, not actual distribution.
 def setUp(self):
  self.entries=[('package/vendor/x86_64-unknown-linux-musl/bin/codex',b'fixture entry',0o755),('package/vendor/x86_64-unknown-linux-musl/bin/codex-code-mode-host',b'fixture host',0o755)]
  self.hashes={Path(n).name:hashlib.sha256(b).hexdigest() for n,b,_ in self.entries}
 def check(self,entries,err=None):
  archive=io.BytesIO()
  with tarfile.open(fileobj=archive,mode='w:gz') as ar:
   for n,b,mode in entries:
    info=tarfile.TarInfo(n);info.mode=mode;info.size=len(b);ar.addfile(info,io.BytesIO(b))
  with tempfile.TemporaryDirectory() as d,patch.object(stage,'NPM_REQUIRED',self.hashes),contextlib.redirect_stdout(io.StringIO()) as output:
   if err:
    with self.assertRaisesRegex(ValueError,err):stage.extract_npm(archive.getvalue(),Path(d)/'native')
   else:
    bins,hashes=stage.extract_npm(archive.getvalue(),Path(d)/'native')
    self.assertEqual(hashes,self.hashes)
    self.assertEqual({n:Path(v).read_bytes() for n,v in bins.items()},{Path(n).name:b for n,b,_ in self.entries})
   return output.getvalue()
 def test_publisher_omits_standalone_and_retains_two_exact_bins(self):
  self.assertEqual(set(stage.NPM_REQUIRED),{'codex','codex-code-mode-host'})
  self.assertEqual(stage.NPM_REQUIRED['codex'],'b8c20a7af7f4608bd02dea61981fa42de10e49101ae19bfa9bff1ed6bc400ec0')
  self.assertEqual(stage.NPM_REQUIRED['codex-code-mode-host'],'9e405bebceecda7cbcdebd5aa42e32528216344eb5cf1dca32adcafba0d64930')
  out=json.loads(self.check(self.entries+[('package/vendor/x86_64-unknown-linux-musl/codex-path/rg',b'rg fixture',0o755)]))
  self.assertEqual(out['present'],self.hashes)
  self.assertEqual(out['unexpectedBinaryCount'],0)
 def test_standalone_or_unexpected_bins_fail_closed_and_no_paths_leak(self):
  for n in ('package/vendor/x86_64-unknown-linux-musl/bin/codex-exec-server','package/vendor/x86_64-unknown-linux-musl/bin/unknown','package/decoy/codex','package/codex-decoy'):
   out=json.loads(self.check(self.entries+[(n,b'synthetic unexpected',0o755)],'unexpected native binary'))
   self.assertEqual(out['unexpectedBinaryCount'],1)
   self.assertEqual(len(out['rejectedMembers']),1)
   detail=out['rejectedMembers'][0]
   expected=n if n.startswith('package/vendor/x86_64-unknown-linux-musl/') else '[redacted]'
   self.assertEqual(detail,{'path':expected,'type':'file','mode':'0755','sha256':hashlib.sha256(b'synthetic unexpected').hexdigest()})
   self.assertFalse(out['rejectedMembersTruncated'])
   self.assertNotIn('synthetic unexpected',json.dumps(out))
 def test_inventory_has_bounded_count_and_sanitized_path(self):
  prefix='package/vendor/x86_64-unknown-linux-musl/bin/'
  entries=[(prefix+'extra'+str(i),b'opaque',0o755) for i in range(130)]
  entries.insert(0,(prefix+'unsafe\nname',b'opaque',0o755))
  out=json.loads(self.check(self.entries+entries,'unexpected native binary'))
  self.assertEqual(out['unexpectedBinaryCount'],131)
  self.assertEqual(len(out['rejectedMembers']),128)
  self.assertTrue(out['rejectedMembersTruncated'])
  self.assertEqual(out['rejectedMembers'][0]['path'],'[redacted]')
  self.assertNotIn('unsafe',json.dumps(out))
 def test_exact_paths_missing_or_duplicate_fail(self):
  self.check(self.entries[:1],'layout missing')
  self.check(self.entries+self.entries[:1],'duplicate native binary')
  self.check([('package/bin/codex',b'fixture entry',0o755),self.entries[1]],'unexpected native binary')
 def test_digest_and_executable_fail_closed(self):
  n,b,m=self.entries[0]
  self.check([(n,b'altered',m),self.entries[1]],'native binary digest mismatch')
  self.check([(n,b,0o644),self.entries[1]],'native binary not executable')
if __name__=='__main__':unittest.main(verbosity=2)
