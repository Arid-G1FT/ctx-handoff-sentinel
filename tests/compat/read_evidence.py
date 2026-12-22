"""Run the shared contract through Codex's actual parser and byte/range evidence ledger."""
import json
import os
import sys
import tempfile
from pathlib import Path

root=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(root/'codex-plugin'/'skill'/'scripts'))
import guard
import recovery
import shell_writes

def check(case, tmp):
    name,steps,expected,cross=case
    path=tmp/'sample.txt'
    state={'root':str(tmp),'files':['sample.txt']}
    saw=False
    for st in steps:
        if st[0]=='list':
            assert shell_writes.read_request({'cmd':'git ls-files'},str(tmp)) is None
            continue
        if st[0]=='write':
            recovery.suspend_written(state,{os.path.normcase('sample.txt')})
            continue
        letter,first,last,*special=st
        saw=True
        lines=[letter+str(i) for i in range(1,5)]
        path.write_bytes(('\n'.join(lines)+'\n').encode())
        cmd='Get-Content -LiteralPath sample.txt | Select-Object -Skip %d -First %d'%(first-1,last-first+1)
        req=shell_writes.read_request({'cmd':cmd},str(tmp))
        assert req is not None, (name,cmd)
        output='\n'.join(lines[first-1:last])+'\n'
        if 'different' in special: output='different body\n'
        if 'no-version' in special: path.unlink()
        recovery.observe_content(state,req,{'output':output,'exit_code':0},'case-'+name)
    row=state.get('liveReads',{}).get('rows',{}).get('sample.txt',{})
    actual=recovery.read_status(row) if saw else 'none'
    assert (actual,bool(row.get('crossVersion')))==(expected,cross), (name,actual,row)
    print('PASS Codex',name,actual)
if __name__=='__main__':
    with tempfile.TemporaryDirectory() as t:
        for case in json.loads(Path(__file__).with_name('read-evidence.json').read_text()):
            check(case,Path(t))


    f=json.loads(Path(__file__).with_name('report-coverage.json').read_text())
    with tempfile.TemporaryDirectory() as t:
        paths=['m%d.txt'%i for i in range(f['written'])]
        report=dict(verdict='green',files=[dict(path=p,reason='synthetic write') for p in paths[:f['reported']]],constraints=[],nextStep='check',verify=['npm test'],unknowns=[])
        result=guard.assess(t,report,paths,'partial',pins=[],evidence_complete=False)
        assert result['level']!='red' and result['counts']['missing']==f['written']-f['reported']
        assert all(x.get('contentRef') is None for x in recovery.initial(result)['files'])
        print('PASS Codex report-only denominator',f['written'],f['reported'])
