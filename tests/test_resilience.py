import http.client
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from pirten_native import resilience as r
from pirten_native.cli import snapshot
from pirten_native.checkpoint import History


class Resilience(unittest.TestCase):
    @patch.object(r.time,'sleep')
    def test_connect_and_http(self, sleep):
        upstream=Mock()
        def response(code, value=None):
            x=Mock(status=code)
            x.getheader.return_value=value
            return x
        upstream.getresponse.side_effect=[response(429,'5'),response(200)]
        establish=Mock(side_effect=[OSError(),Mock(),Mock()])
        self.assertEqual(r.post(upstream,establish,'/',b'x',{}).status,200)
        self.assertEqual([c.args[0] for c in sleep.call_args_list],[2,5])
        self.assertEqual(upstream.request.call_count,2)
        for code in (400,401,403,200,502,503,429):
            upstream.reset_mock()
            upstream.getresponse.side_effect=[response(code)]*3
            self.assertEqual(r.post(upstream,Mock(),'/',b'x',{}).status,code)
            self.assertEqual(upstream.request.call_count,3 if code in (502,503,429) else 1)
        upstream.getresponse.side_effect=[response(429,'500')]
        self.assertEqual(r.post(upstream,Mock(),'/',b'x',{}).status,429)
        upstream.reset_mock()
        upstream.getresponse.side_effect=http.client.RemoteDisconnected()
        with self.assertRaises(http.client.RemoteDisconnected):
            r.post(upstream,Mock(),'/',b'x',{})
        self.assertEqual(upstream.request.call_count,1)

    def test_changes_and_cycles(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)
            work=base/'work'
            work.mkdir()
            h=History(base,work)
            state={'head':h.save('start',snapshot)}
            def step(value):
                (work/'HANDOFF.md').write_text(state['head'])
                (work/'main').write_text(value)
                old=state['head']
                state['head']=h.save('test',snapshot)
                return r.stalled(h,state,old)
            self.assertEqual([step(c) for c in 'aaaababab'],[False,False,False,True,False,False,False,True,True])

    @patch.object(r.time,'sleep')
    def test_local_wire(self,sleep):
        import socket
        import threading
        threads=[]
        codes=iter([503,429,200])
        def serve(sock,code):
            with sock:
                data=b''
                while b'\r\n\r\n' not in data:
                    part=sock.recv(1024)
                    if not part: return
                    data+=part
                if not data.endswith(b'demo'): sock.recv(4)
                sock.sendall(f'HTTP/1.1 {code} test\r\nContent-Length: 2\r\nRetry-After: 1\r\n\r\nok'.encode())
        def connect():
            client,peer=socket.socketpair()
            thread=threading.Thread(target=serve,args=(peer,next(codes)),daemon=True)
            threads.append(thread)
            thread.start()
            return client
        upstream=http.client.HTTPSConnection('example.invalid')
        upstream.auto_open=0
        try:
            result=r.post(upstream,connect,'/v1/responses',b'demo',{})
            self.assertEqual((result.status,result.read()),(200,b'ok'))
            self.assertEqual(sleep.call_count,2)
        finally:
            upstream.close()
            for t in threads: t.join(2)
