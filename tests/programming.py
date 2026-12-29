"""A real two-turn coding task in bwrap. Model outputs are deterministic local fixtures."""
import hashlib
import http.server
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from pirten_native import cli, runtime, meter, checkpoint, delivery

PROGRAM="""set -eu
test ! -e .env
test ! -e blocked
printf 'def total(values):\\n    return sum(values)\\n' >calc.py
cat >test_calc.py <<'ENDTEST'
import unittest
from calc import total
class Addition(unittest.TestCase):
    def test_positive(self):
        self.assertEqual(total([1, 2, 3]), 6)
    def test_empty(self):
        self.assertEqual(total([]), 0)
ENDTEST
python3 -B -m unittest -q test_calc
git init --quiet --template=
git add -- calc.py test_calc.py
git diff --cached --check
git -c user.name=Fixture -c user.email=fixture@localhost commit -qm 'Add total'
printf 'Tested both cases.\\n' >HANDOFF.md
printf 'IMPLEMENTATION_GREEN\\n'
"""
REVIEW="""set -eu
git show --check --format= HEAD
git diff --exit-code HEAD -- calc.py test_calc.py
test -s calc.py && test -s test_calc.py
python3 -B -m unittest -q test_calc
printf 'Independent rerun passed.\\n' >>HANDOFF.md
printf 'REVIEW_GREEN\\n'
"""
calls=[]
errors=[]


class Fixture(http.server.BaseHTTPRequestHandler):
    def log_message(self,*a): pass

    def do_POST(self):
        try:
            assert self.path=='/v1/responses'
            assert self.headers['Authorization']=='Bearer SYNTHETIC'
            data=self.rfile.read(int(self.headers['Content-Length']))
            if self.headers.get('Content-Encoding')=='zstd':
                from compression import zstd
                data=zstd.decompress(data)
            request=json.loads(data)
            inputs=request.get('input',[])
            prompt=json.dumps(inputs,ensure_ascii=False)
            review='独立验收。对照指定目标' in prompt
            outputs=[item for item in inputs if item.get('type','').endswith('call_output')]
            calls.append((review,bool(outputs)))
            if not outputs:
                store='fixture.git' if self.restricted else '.git'
                command='export GIT_DIR=/workspace/'+store+' GIT_WORK_TREE=/workspace\n'+(REVIEW if review else PROGRAM)
                js='text(await tools.exec_command('+json.dumps({'cmd':command})+'))'
                item=dict(type='custom_tool_call',namespace='functions',id='ct_1',
                          name='exec',input=js,call_id='cb_1')
            else:
                result=json.dumps(outputs,ensure_ascii=False)
                if ('REVIEW_GREEN' if review else 'IMPLEMENTATION_GREEN') not in result:
                    errors.append(('missing execution marker',len(result),'error' in result.lower()))
                    report=dict(status='blocked',evidence='No verified execution')
                else: report=dict(status='complete',evidence='两项 Python 测试通过')
                item=dict(type='message',role='assistant',id='msg_1',
                          content=[dict(type='output_text',text=json.dumps(report))])
            self.send_response(200)
            self.send_header('Content-Type','text/event-stream')
            self.end_headers()
            rid='resp_'+str(len(calls))
            events=[dict(type='response.created',response=dict(id=rid)),dict(type='response.output_item.done',item=item),
                    dict(type='response.completed',response=dict(id=rid,status='completed',output=[item],
                         usage=dict(input_tokens=24,output_tokens=6,total_tokens=30)))]
            for event in events: self.wfile.write(('data: '+json.dumps(event)+'\n\n').encode())
        except Exception as e:
            errors.append(type(e).__name__)
            self.send_error(500)


def serve(peer):
    with peer: Fixture(peer,('127.0.0.1',0),None)


def connect(route,name,secure=False,**kw):
    assert name==cli.HOST and secure
    local,peer=socket.socketpair()
    threading.Thread(target=serve,args=(peer,),daemon=True).start()
    return local


def snapshot(root):
    return {path.name:hashlib.sha256(path.read_bytes()).hexdigest() for path in root.iterdir()}


def scenario(restricted):
    Fixture.restricted=restricted
    calls.clear()
    errors.clear()
    os.umask(0o077)
    with tempfile.TemporaryDirectory() as temp:
        run=Path(temp)
        src=run/'source'
        src.mkdir()
        (src/'README.md').write_text('Synthetic project')
        (src/'.env').write_text('fixture')
        original=snapshot(src)
        copies=run/'copies'
        copies.mkdir()
        work=cli.make_copy(src,copies)
        for name,v in dict(passwd=f'agent:x:{os.getuid()}:{os.getgid()}:agent:/home/agent:/bin/bash\n',
                           group=f'agent:x:{os.getgid()}:agent\n',hosts='127.0.0.1 localhost\n',nsswitch='hosts: files\n').items():
            (run/('nsswitch.conf' if name=='nsswitch' else name)).write_text(v)
        with cli.Gateway(str(run/'api.sock'),'SYNTHETIC') as api,patch.object(cli,'connect',connect):
            api.start()
            ledger=meter.Ledger(run,work,dict(max_requests=6,requests_per_round=3))
            guard=runtime.Runtime(api,None,ledger,work,dict(workspace_mib=128,min_free_mib=128),cli.verify_resume)
            cmd=cli.command(cli.binary(),work,run,'loop')
            cmd[-2]=cmd[-2].replace('supports_websockets = true','supports_websockets = false')
            env={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8','XDG_RUNTIME_DIR':'/run/user/'+str(os.getuid())}
            cmd=['/usr/bin/systemd-run','--user','--scope','--quiet','-p','TasksMax=512','--']+cmd
            result=cli.run_milestone(cmd,env,'Create a total function and test two cases.',2,work,run/'state',
                                      restricted,0,True,True,guard=guard)
            assert result==0,(result,calls,errors)
            assert not errors and calls==[(False,False),(False,True),(True,False),(True,True)],(calls,errors)
            assert snapshot(src)==original and not (work/'.env').exists()
            assert (work/'HANDOFF.md').read_text()=='Tested both cases.\nIndependent rerun passed.\n'
            assert (work/'calc.py').read_text()=='def total(values):\n    return sum(values)\n'
            assert (work/('fixture.git' if restricted else '.git')/'HEAD').is_file()
            history=checkpoint.History(run,work)
            commits=history.git('rev-list','main').splitlines()
            assert len(commits)==3
            patchdata=delivery.checked_patch(history,commits[-1],commits[0])
            assert b'calc.py' in patchdata and b'test_calc.py' in patchdata
            assert ledger.data['requests']==4 and ledger.data['reports']==4
            print('PASS actual CLI shell, Git, Python, handoffs, patch replay, unchanged source, restricted',restricted)


for restricted in (True,False): scenario(restricted)
