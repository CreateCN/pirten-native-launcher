import concurrent.futures
import contextlib
import http.client
import json
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from websockets.frames import OP_TEXT,OP_CONT
from websockets.server import ServerProtocol
from websockets.http11 import Request
from websockets.sync.client import unix_connect

from pirten_native import cli, meter


USAGE=b'{"type":"response.completed","response":{"usage":{"input_tokens":4,"output_tokens":6}}}'


class Meter(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base=Path(folder.name)
        self.work=self.base/'project-mockwork'
        self.gate=SimpleNamespace(permit=None)

    def test_racing_requests_and_resumption(self):
        progress={}
        cap={'max_requests':15,'requests_per_round':12}
        ledger=meter.Ledger(self.base,self.work,cap)
        ledger.begin(progress)
        with ledger.round(1,self.gate) as permit:
            def reserve(i):
                try: permit.reserve('ws' if i%2 else 'http')
                except meter.Denied: return 0
                return 1
            with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
                self.assertEqual(sum(pool.map(reserve,range(24))),12)
        resumed=meter.Ledger(self.base,self.work,cap)
        resumed.begin(progress)
        with resumed.round(2,self.gate) as second:
            with self.assertRaises(meter.Denied): permit.reserve('ws')
            for _ in range(3): second.reserve('http')
            with self.assertRaises(meter.Denied): second.reserve('http')
        self.assertEqual(meter.read(resumed.path)['requests'],15)
        self.assertEqual(resumed.path.stat().st_mode&0o777,0o600)
        resumed.path.unlink()
        with self.assertRaises(SystemExit): resumed.begin(progress)

    def test_usage_parser_price(self):
        limits=dict(max_cost_cents=1,input_cents_per_million=100000,output_cents_per_million=100000)
        ledger=meter.Ledger(self.base,self.work,limits)
        ledger.begin({})
        with ledger.round(1,self.gate) as permit:
            permit.reserve('http')
            parser=meter.Reports(permit,True)
            for piece in (b'event: e\ndata: ',USAGE[:7],USAGE[7:],b'\r\n\n'):
                parser.push(piece)
            self.assertEqual(ledger.data['reports'],1)
            self.assertEqual(meter.microcents(ledger.data),1000000)
            with self.assertRaises(meter.Denied): permit.reserve('http')
        for bad in ({'max_cost_cents':1},{'requests_per_round':True},{'max_requests':0},{'price':None}):
            with self.assertRaises(ValueError): meter.validate(bad)

    @contextlib.contextmanager
    def relay(self,limits):
        path=str(self.base/'api.sock')
        ledger=meter.Ledger(self.base,self.work,limits)
        ledger.begin({})
        with cli.Gateway(path,'synthetic') as server,ledger.round(1,server):
            t=threading.Thread(target=server.serve_forever,args=(0.05,),daemon=True)
            t.start()
            try: yield ledger,path
            finally:
                server.shutdown()
                t.join(3)

    def test_http_retry_metered(self):
        codes=iter([503,200,200])
        def send(sock,code):
            with sock,sock.makefile('rb') as stream:
                if not stream.readline(): return
                headers=http.client.parse_headers(stream)
                data=stream.read(int(headers.get('Content-Length')))
                if not data: return
                body=b'data: '+USAGE+b'\n\n'
                sock.sendall(f'HTTP/1.1 {code} ok\r\nContent-Type: text/event-stream\r\nContent-Length: {len(body)}\r\n\r\n'.encode()+body)
        def connect(*args):
            a,b=socket.socketpair()
            threading.Thread(target=send,args=(b,next(codes)),daemon=True).start()
            return a
        def request(path):
            c=http.client.HTTPConnection('localhost')
            c.sock=socket.socket(socket.AF_UNIX)
            c.sock.settimeout(4)
            c.sock.connect(path)
            try:
                c.request('POST','/v1/responses',b'{"input":"synthetic-private-data"}')
                r=c.getresponse()
                r.read()
                return r.status
            finally: c.close()
        with self.relay(dict(max_requests=2)) as (ledger,path), patch.object(cli,'connect',connect),patch('pirten_native.resilience.time.sleep'):
            self.assertEqual(request(path),200)
            self.assertEqual(request(path),429)
            self.assertEqual(ledger.data['http'],2)
            up,down=ledger.data['traffic'][cli.HOST]
            self.assertEqual(up,2*len(b'{"input":"synthetic-private-data"}'))
            self.assertEqual(down,len(b'data: '+USAGE+b'\n\n'))
            self.assertEqual(ledger.data['reports'],1)
            self.assertNotIn('synthetic',ledger.path.read_text())

    def test_websocket_fragmented_messages(self):
        received=[]
        def send(sock):
            proto=ServerProtocol()
            with sock:
                sock.settimeout(5)
                while data:=sock.recv(32768):
                    proto.receive_data(data)
                    for event in proto.events_received():
                        if isinstance(event,Request):
                            proto.send_response(proto.accept(event))
                        elif event.opcode in (OP_TEXT,OP_CONT) and event.fin:
                            received.append(True)
                            proto.send_text(USAGE)
                    cli.flush_ws(sock,proto)
        def connect(*args):
            a,b=socket.socketpair()
            threading.Thread(target=send,args=(b,),daemon=True).start()
            return a
        with self.relay(dict(max_tokens=20)) as (ledger,path),patch.object(cli,'connect',connect):
            with unix_connect(path,uri='ws://localhost/v1/responses',compression=None,close_timeout=1,open_timeout=4) as ws:
                ws.send(['hello','!'])
                self.assertEqual(ws.recv(timeout=4).encode(),USAGE)
                ws.send('second')
                self.assertEqual(ws.recv(timeout=4).encode(),USAGE)
                ws.send('third')
                from websockets.exceptions import ConnectionClosed
                with self.assertRaises(ConnectionClosed): ws.recv(timeout=4)
            self.assertEqual(len(received),2)
            self.assertEqual(ledger.data['ws'],2)
            self.assertEqual(ledger.data['traffic'][cli.HOST],[12,2*len(USAGE)])
            self.assertEqual(ledger.data['reports'],2)
            self.assertTrue(ledger.active.denied.is_set())

    def test_worker_termination(self):
        import sys
        from pirten_native.runtime import Runtime
        ledger=meter.Ledger(self.base,self.work,dict(max_requests=1))
        guard=Runtime(self.gate,None,ledger)
        guard.begin({})
        with guard.process([sys.executable,'-I','-c','import time; time.sleep(30)'],1) as proc:
            self.gate.permit.reserve('ws')
            with self.assertRaises(meter.Denied): self.gate.permit.reserve('http')
            self.assertNotEqual(proc.wait(timeout=4),0)
        self.assertEqual(guard.stop_code,29)
        self.assertIsNone(self.gate.permit)

    def test_web_traffic(self):
        import ssl
        path=str(self.base/'web.sock')
        domain='docs.python.org'
        ledger=meter.Ledger(self.base,self.work,{})
        ledger.begin({})
        server=cli.Gateway(path,'',[domain])
        server.route=(('http','127.0.0.1',1234),True)
        outgoing=ssl.MemoryBIO()
        client=ssl.create_default_context().wrap_bio(ssl.MemoryBIO(),outgoing,server_hostname=domain)
        with self.assertRaises(ssl.SSLWantReadError): client.do_handshake()
        hello=outgoing.read()
        left,right=socket.socketpair()
        with server,ledger.round(1,server),left,right,patch.object(cli,'connect',return_value=left):
            right.settimeout(4)
            thread=threading.Thread(target=server.serve_forever,args=(0.05,),daemon=True)
            thread.start()
            try:
                with socket.socket(socket.AF_UNIX) as local:
                    local.settimeout(4)
                    local.connect(path)
                    local.sendall(b'CONNECT docs.python.org:443 HTTP/1.1\r\n\r\n')
                    self.assertIn(b'200',local.recv(1024))
                    local.sendall(hello)
                    self.assertEqual(right.recv(len(hello)),hello)
                    right.sendall(b'12345')
                    self.assertEqual(local.recv(5),b'12345')
                self.assertEqual(ledger.data['traffic'],{domain:[len(hello),5]})
            finally:
                server.shutdown()
                thread.join(3)
        self.assertEqual(meter.read(ledger.path)['traffic'][domain],[len(hello),5])
