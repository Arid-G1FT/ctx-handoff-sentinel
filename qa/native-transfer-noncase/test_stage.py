import unittest,io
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
if __name__=='__main__':unittest.main(verbosity=2)
