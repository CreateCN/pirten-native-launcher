"""Local synthetic endpoints. No external hosts or LAN probes."""
from contextlib import redirect_stdout
import io
from pathlib import Path
import socket
import ssl
import tempfile
import unittest
from unittest.mock import patch

from pirten_native import cli, meter


class Network(unittest.TestCase):
    def test_address_filters_and_pinning(self):
        for domain in ['test.lan','127.0.0.1','localhost','api.ts.net','example.internal',
                       'x.localhost','[::1]','*.example.org','site.org:443','K.example.org']:
            with self.subTest(domain=domain),self.assertRaises(ValueError): cli.domain(domain)
        for ip in ('127.0.0.1','172.16.1.1','192.168.1.1','169.254.1.1','198.18.0.1',
                   '100.64.0.1','10.1.1.1','0.0.0.0','224.1.0.1'):
            entries=[(0,0,0,'',('93.184.216.34',443)),(0,0,0,'',(ip,443))]
            with self.subTest(ip=ip),patch.object(socket,'getaddrinfo',return_value=entries),self.assertRaises(ValueError):
                cli.addresses('example.org')
        with patch.object(socket,'getaddrinfo',side_effect=AssertionError('unexpected DNS')),patch.object(socket,'create_connection') as dial:
            cli.connect((None,False),'example.org',checked=['93.184.216.34'])
            dial.assert_called_once_with(('93.184.216.34',443),8)
        proxy=cli.endpoint('socks5h://127.0.0.1:1080')
        with patch.object(cli,'addresses',side_effect=AssertionError('local lookup')),patch.object(cli,'tunnel') as tunnel:
            cli.connect((proxy,True),'example.org')
            tunnel.assert_called_once_with(proxy,'example.org')

    def test_explicit_routes_only(self):
        cfg=dict(mode='auto',url='http://127.0.0.1:7890',fallback_direct=False,remote_dns=True)
        with patch.object(cli,'connect',side_effect=OSError()) as attempt:
            for policy,allow,expected in [('auto',False,1),('proxy',True,1),('auto',True,2)]:
                attempt.reset_mock()
                with self.assertRaises(SystemExit): cli.choose(cfg|{'fallback_direct':allow},policy,'example.org')
                self.assertEqual(attempt.call_count,expected)
                if expected==1: self.assertIsNotNone(attempt.call_args.args[0][0])
        with patch.object(cli,'connect') as attempt,redirect_stdout(io.StringIO()):
            cli.choose(cfg,'direct','example.org')
            self.assertIsNone(attempt.call_args.args[0][0])

    def test_startup_tls_retry_same_proxy(self):
        cfg=dict(mode='auto',url='http://127.0.0.1:7890',fallback_direct=False,remote_dns=True)
        route=(cli.endpoint(cfg['url']),True)
        with patch.object(cli,'tunnel') as dial, patch.object(cli,'tls') as handshake, patch.object(cli.time,'sleep') as pause:
            handshake.side_effect=[TimeoutError(),ssl.SSLEOFError(),io.BytesIO()]
            self.assertEqual(cli.choose(cfg,'auto','example.org'),route)
            self.assertEqual(pause.call_count,2)
            self.assertEqual([c.args for c in dial.call_args_list],[(route[0],'example.org')]*3)
            handshake.side_effect=TimeoutError()
            with self.assertRaisesRegex(SystemExit,'连接超时'): cli.choose(cfg,'auto','example.org')
            self.assertEqual(dial.call_count,6)
            handshake.side_effect=ssl.SSLCertVerificationError('private detail')
            with self.assertRaisesRegex(SystemExit,'证书验证失败') as err:
                cli.choose(cfg|{'fallback_direct':True},'auto','example.org')
            self.assertNotIn('private detail',str(err.exception))
            self.assertEqual(dial.call_count,7)

    def test_short_socks_replies(self):
        class Stream:
            def __init__(self):
                self.data=bytearray(b'\x05\x00\x05\x00\x00\x01\x00\x00\x00\x00\x00\x00')
                self.sent=[]
            def recv(self,n,*args): return bytes([self.data.pop(0)]) if self.data else b''
            def close(self): pass
            def sendall(self,data): self.sent.append(data)
        s=Stream()
        with patch.object(socket,'create_connection',return_value=s):
            self.assertIs(cli.tunnel(('socks5h','localhost',8910),'example.org'),s)
            self.assertIn(b'\x03\x0bexample.org',s.sent[1])
            self.assertFalse(s.data)
            with self.assertRaises(OSError): cli.exact(s,1)

    def test_api_gate_and_revocation(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)
            ledger=meter.Ledger(base,base/'project-abcdefgh',{})
            ledger.begin({})
            path=str(base/'api.sock')
            with cli.Gateway(path,'SYNTHETIC') as server,patch.object(cli,'connect',side_effect=AssertionError('network request')) as dial:
                server.start()
                with ledger.round(1,server) as permit:
                    for url in ('//v1/responses','/other','/v1/responses?x=1'):
                        with socket.socket(socket.AF_UNIX) as sock:
                            sock.settimeout(3)
                            sock.connect(path)
                            sock.sendall(f'POST {url} HTTP/1.1\r\nContent-Length: 2\r\n\r\n{{}}'.encode())
                            self.assertIn(b'403',sock.recv(1024))
                    dial.assert_not_called()
                    a,b=socket.socketpair()
                    with a,b:
                        permit.track(a)
                        a.sendall(b'ok')
                        self.assertEqual(b.recv(2),b'ok')
                    c,d=socket.socketpair()
                    permit.track(c)
                with c,d:
                    d.settimeout(1)
                    self.assertFalse(d.recv(1))
                    with self.assertRaises(meter.Denied): permit.track(c)
            self.assertFalse(server.worker.is_alive())

    def test_wrong_sni_never_opens_server_connection(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)
            path=str(base/'web.sock')
            ledger=meter.Ledger(base,base/'project-abcdefgh',{})
            ledger.begin({})
            with cli.Gateway(path,'',['example.org']) as web,patch.object(cli,'connect') as dial:
                web.start()
                web.route=(('http','127.0.0.1',15000),True)
                with ledger.round(1,web),socket.socket(socket.AF_UNIX) as sock:
                    sock.settimeout(3)
                    sock.connect(path)
                    sock.sendall(b'CONNECT example.org:443 HTTP/1.1\r\n\r\n')
                    self.assertIn(b'200',sock.recv(1024))
                    with self.assertRaises((ssl.SSLEOFError,ConnectionResetError)):
                        ssl.create_default_context().wrap_socket(sock,server_hostname='other.invalid')
                dial.assert_not_called()
