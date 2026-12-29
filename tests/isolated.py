"""Real Codex, real outer profiles and host gateway. All API replies are synthetic."""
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
from pirten_native import cli, runtime, meter

calls=[]


class Stub(http.server.BaseHTTPRequestHandler):
    def log_message(self,*a): pass

    def do_POST(self):
        data=self.rfile.read(int(self.headers['Content-Length']))
        if self.headers.get('Content-Encoding')=='zstd':
            from compression import zstd
            data=zstd.decompress(data)
        request=json.loads(data)
        prompt=json.dumps(request.get('input',[]),ensure_ascii=False)
        audit='PIRTEN_READONLY_REVIEW' in prompt
        if audit:
            if 'spawn_agent' in prompt: return self.send_error(400)
            calls.append('audit')
        elif '以下 JSON 是外部只读审查报告' in prompt:
            calls.append('review')
        else: calls.append('work')
        report=dict(status='complete',evidence='synthetic result')
        item=dict(type='message',role='assistant',id='msg_1',content=[dict(type='output_text',text=json.dumps(report))])
        self.send_response(200)
        self.send_header('Content-Type','text/event-stream')
        self.end_headers()
        for x in [dict(type='response.created',response=dict(id='resp_1')),dict(type='response.output_item.done',item=item),dict(type='response.completed',response=dict(id='resp_1',status='completed',output=[item],usage=dict(input_tokens=12,output_tokens=4,total_tokens=16)))]:
            self.wfile.write(('data: '+json.dumps(x)+'\n\n').encode())


def serve(peer):
    with peer: Stub(peer,('127.0.0.1',0),None)


def mock_connect(route,name,secure=False,**kw):
    assert name==cli.HOST and secure
    left,right=socket.socketpair()
    threading.Thread(target=serve,args=(right,),daemon=True).start()
    return left


EXERCISE="""
if auditor:
    import errno
    assert not os.path.exists('/run/pirten/web.sock')
    assert 'HTTPS_PROXY' not in os.environ
    assert not os.path.exists('/home/agent/isolation-probe')
    open('/home/agent/isolation-probe','w').close()
    for path in ('/workspace/HANDOFF.md','/workspace/should-not-exist'):
        try: open(path,'a').close()
        except OSError as e: assert e.errno in (errno.EROFS,errno.EACCES)
        else: raise SystemExit(99)
"""
with tempfile.TemporaryDirectory() as temp:
    run=Path(temp)
    work=run/'project-12345678'
    work.mkdir(mode=0o700)
    for name,v in dict(passwd=f'agent:x:{os.getuid()}:{os.getgid()}:agent:/home/agent:/bin/bash\n',group=f'agent:x:{os.getgid()}:agent\n',hosts='127.0.0.1 localhost\n',nsswitch='hosts: files\n').items():
        (run/('nsswitch.conf' if name=='nsswitch' else name)).write_text(v)
    with cli.Gateway(str(run/'api.sock'),'synthetic') as api, cli.Gateway(str(run/'web.sock'),'',{'example.org'}) as web,patch.object(cli,'connect',mock_connect):
        for s in (api,web): threading.Thread(target=s.serve_forever,daemon=True).start()
        ledger=meter.Ledger(run,work,dict(requests_per_round=3,max_requests=4))
        guard=runtime.Runtime(api,web,ledger,work,dict(workspace_mib=128,min_free_mib=128),cli.verify_resume)
        cmd=cli.command(cli.binary(),work,run,'loop')
        cmd[-2]=cmd[-2].replace('supports_websockets = true','supports_websockets = false').replace('if auditor:',EXERCISE+'\nif auditor:',1)
        cmd[-2]=cmd[-2].replace('        after=handoff()',"""        with open('/workspace/HANDOFF.md','a') as f: f.write('done')
        after=handoff()""")
        env={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8','XDG_RUNTIME_DIR':'/run/user/'+str(os.getuid())}
        cmd=['/usr/bin/systemd-run','--user','--scope','--quiet','-p','TasksMax=512','--']+cmd
        result=cli.run_milestone(cmd,env,'verify',2,work,run/'state',True,0,True,True,guard=guard,auditors=2)
        assert result==0,(result,calls)
        assert calls==['work','audit','audit','review'],calls
        assert not (work/'should-not-exist').exists()
        assert (work/'HANDOFF.md').read_text()=='donedone'
        assert ledger.data['requests']==4 and ledger.data['round_requests']==3
        assert ledger.data['reports']==4 and ledger.data['output']==16
        print('PASS read-only workspace, no web, distinct HOME, shared API budget, real CLI and quota')
