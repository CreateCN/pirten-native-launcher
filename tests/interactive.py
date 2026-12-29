"""Real Codex terminal in bwrap, a private PTY and a simulated WebSocket provider."""
import errno
import os
import json
from pathlib import Path
import pty
import re
import select
import socket
import sys
import tempfile
import termios
import threading
import time
from unittest.mock import patch

from websockets.frames import OP_TEXT,OP_CONT
from websockets.http11 import Request
from websockets.server import ServerProtocol

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from pirten_native import cli, meter

seen=[]
failed=[]
tools=[]


def simulate(peer):
    with peer:
        try:
            proto=ServerProtocol()
            message=bytearray()
            while data:=peer.recv(65536):
                proto.receive_data(data)
                for event in proto.events_received():
                    if isinstance(event,Request):
                        assert event.path=='/v1/responses'
                        assert event.headers['Authorization']=='Bearer SYNTHETIC'
                        proto.send_response(proto.accept(event))
                        continue
                    if event.opcode not in (OP_TEXT,OP_CONT): continue
                    message.extend(event.data)
                    if not event.fin: continue
                    request=json.loads(message)
                    message.clear()
                    seen.append(request.get('type'))
                    warm=request.get('generate',True) is False
                    if not warm:
                        def inventory(node):
                            if isinstance(node,list):
                                for child in node: yield from inventory(child)
                            elif isinstance(node,dict):
                                if 'name' in node: yield node['name']
                                if 'type' in node: yield node['type']
                                for key in ('tools','input'): yield from inventory(node.get(key))
                        declared=set(inventory(request))
                        tools.append(('spawn_agent' in declared,any(t.startswith('web_search') for t in declared)))
                    item=dict(type='message',role='assistant',id='msg_1',
                              content=[dict(type='output_text',text='PIRTEN_PTY_OK')])
                    events=[dict(type='response.created',response=dict(id='r1'))]
                    if not warm: events.append(dict(type='response.output_item.done',item=item))
                    events.append(dict(type='response.completed',response=dict(
                        id='r1',status='completed',output=[] if warm else [item],
                        usage=dict(input_tokens=10,output_tokens=5,total_tokens=15))))
                    for evt in events: proto.send_text(json.dumps(evt).encode())
                cli.flush_ws(peer,proto)
        except (BrokenPipeError,ConnectionResetError): pass
        except Exception as e: failed.append(type(e).__name__)


def connect(route,name,secure=False,**kw):
    assert name==cli.HOST and secure
    a,b=socket.socketpair()
    threading.Thread(target=simulate,args=(b,),daemon=True).start()
    return a


def exercise(slots):
    failed.clear()
    seen.clear()
    tools.clear()
    with tempfile.TemporaryDirectory() as tmp:
        run=Path(tmp)
        work=run/'project-00000000'
        work.mkdir(mode=0o700)
        for k,v in {'passwd':f'agent:x:{os.getuid()}:{os.getgid()}:agent:/home/agent:/bin/bash\n',
                    'group':f'agent:x:{os.getgid()}:agent\n','hosts':'127.0.0.1 localhost\n',
                    'nsswitch.conf':'hosts: files\n'}.items():
            (run/k).write_text(v)
        with cli.Gateway(str(run/'api.sock'),'SYNTHETIC') as gate,patch.object(cli,'connect',connect):
            cmd=cli.command(cli.binary(),work,run,'run')+[str(slots)]
            ledger=meter.Ledger(run,work,dict(max_requests=8),interactive=True)
            ledger.begin({})
            with ledger.round(1,gate):
                pid,fd=pty.fork()
                if not pid:
                    termios.tcsetwinsize(0,(36,120))
                    os.execve(cmd[0],cmd,{'PATH':'/usr/bin:/bin','LANG':'C.UTF-8'})
                t=threading.Thread(target=gate.serve_forever,args=(.05,),daemon=True)
                t.start()
                screen=bytearray()
                def pump(stop,timeout):
                    end=time.monotonic()+timeout
                    while time.monotonic()<end:
                        if not select.select([fd],[],[],.1)[0]: continue
                        try: data=os.read(fd,65536)
                        except OSError as e:
                            if e.errno==errno.EIO: return False
                            raise
                        if not data: return False
                        if b'\x1b[6n' in data: os.write(fd,b'\033[1;1R')
                        screen.extend(data)
                        if any(x in screen for x in stop): return True
                    return False
                try:
                    pump([b'trust',b'Ask Codex',b'workspace'],8)
                    pump([],1)
                    if b'trust' in screen.lower():
                        os.write(fd,b'\r')
                        pump([],1.5)
                    os.write(fd,b'Please reply briefly')
                    pump([],.3)
                    os.write(fd,b'\r')
                    ok=pump([b'PIRTEN_PTY_OK'],18)
                    if not ok:
                        tail=re.sub(rb'\x1b\[[0-9;:?]*[a-zA-Z]',b'',screen)[-400:]
                        raise AssertionError((bytes(tail),seen,failed,tools))
                    assert not failed and tools and tools[-1]==(bool(slots),False),(failed,tools)
                    assert ledger.data['ws'] and not ledger.data['http'] and ledger.data['reports']
                    pump([],.8)
                    os.write(fd,b'/exit')
                    pump([],.4)
                    os.write(fd,b'\r')
                    pump([],3)
                    if b'\x1b[?1049l' not in screen:
                        os.write(fd,b'\x04')
                        pump([],.25)
                        os.write(fd,b'\x04')
                        pump([],4)
                    limit=time.monotonic()+16
                    while True:
                        done,code=os.waitpid(pid,os.WNOHANG)
                        if done:
                            pid=None
                            break
                        if time.monotonic()>=limit: break
                        time.sleep(.1)
                    assert done and code==0,(done,code,re.sub(rb'\x1b\[[0-9;:?]*[a-zA-Z]',b'',screen)[-380:])
                    assert termios.tcgetattr(fd)[3] & termios.ICANON
                    print('PASS Codex interactive WS, clean exit, no web search, agent slots',slots,flush=True)
                finally:
                    if pid:
                        os.kill(pid,9)
                        os.waitpid(pid,0)
                    os.close(fd)
                    gate.shutdown()
                    t.join(2)


for count in (2,0): exercise(count)
