#!/usr/bin/python3 -I
# Independent Linux/Codex hardening of Pirten's native launcher.
# Based on pirten-box.sh sha256 f9d49d84427af677551ddcfb9291807938e9066960b70ec29237abbbd8d173ad
import argparse, json, getpass, http.client, http.server, os, platform, re, resource
import shutil, socket, socketserver, ssl, stat, subprocess, sys, tempfile, threading
from pathlib import Path
from . import meter, runtime, quota, reviewers, workspace

from . import settings, updates, lifecycle, toolchain, VERSION
from .settings import HOST, domain, endpoint
BW='/usr/bin/bwrap'
LIMIT=32*1024**2
# Only the fixed Responses endpoint may upgrade. Terminate both handshakes
# independently, never forward authentication, redirects or arbitrary headers.
from websockets.client import ClientProtocol
from websockets.server import ServerProtocol
from websockets.uri import parse_uri
from websockets.http11 import Request, Response
from websockets.datastructures import Headers
from websockets.protocol import OPEN
from websockets.frames import OP_CLOSE, OP_BINARY, OP_TEXT, OP_CONT
import time

def flush_ws(sock,protocol):
    for data in protocol.data_to_send():
        if data: sock.sendall(data)

def tls_pending(stream):
    # SSL sockets may already hold decrypted records while the file descriptor is idle.
    nested=getattr(stream,'sslobj',None)
    if nested is not None and nested.pending(): return True
    sock=getattr(stream,'socket',stream)
    return isinstance(sock,ssl.SSLSocket) and sock.pending()>0


def relay_ws(local,down,remote,up,first,permit):
    reports=meter.Reports(permit)
    def transfer(src,reader,dst,writer,frames):
        for frame in frames:
            if frame.opcode in (OP_TEXT,OP_BINARY,OP_CONT,OP_CLOSE):
                if src is local and frame.opcode in (OP_TEXT,OP_BINARY):
                    permit.reserve('ws')
                if src is remote and frame.opcode in (OP_TEXT,OP_BINARY,OP_CONT):
                    reports.push(frame.data,frame.fin)
                if frame.opcode!=OP_CLOSE:
                    permit.transfer(HOST,src is local,len(frame.data))
                writer.send_frame(frame)
        flush_ws(src,reader)
        flush_ws(dst,writer)
    transfer(remote,up,local,down,first)
    while up.state is OPEN and down.state is OPEN:
        ready=[remote] if tls_pending(remote) else select.select([local,remote],[],[],600)[0]
        if not ready:
            for sock,proto in ((local,down),(remote,up)):
                proto.send_close(1001)
                flush_ws(sock,proto)
            return
        for src in ready:
            reader,dst,writer=(down,remote,up) if src is local else (up,local,down)
            data=src.recv(65536)
            if not data:
                writer.send_close(1001)
                flush_ws(dst,writer)
                return
            reader.receive_data(data)
            transfer(src,reader,dst,writer,reader.events_received())
            if reader.state is not OPEN: return

class Relay(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.protocol_version="HTTP/1.1"
        self.close_connection=True
        if self.requestline!='GET /v1/responses HTTP/1.1' and self.request_version=='HTTP/1.1': return self.send_error(403)
        if self.path!='/v1/responses': return self.send_error(403)
        if self.request_version!='HTTP/1.1' or 'Content-Length' in self.headers or 'Transfer-Encoding' in self.headers:
            return self.send_error(400)
        down=ServerProtocol(max_size=LIMIT)
        answer=down.accept(Request(self.path,Headers(self.headers.raw_items())))
        if answer.status_code!=101: return self.send_error(400)
        if not self.server.key or not self.permit: return self.send_error(503)
        up=ClientProtocol(parse_uri('wss://'+HOST+self.path),max_size=LIMIT)
        req=up.connect()
        req.headers['Authorization']='Bearer '+self.server.key
        for name in ('OpenAI-Beta','session_id','originator','User-Agent','x-client-request-id','x-codex-turn-state','x-codex-turn-metadata'):
            v=self.headers.get(name,'')
            if v and re.fullmatch(r'[ -~]{1,4096}',v): req.headers[name]=v
        started=False
        try:
            with connect(self.server.route,HOST,True) as remote:
                self.permit.track(remote)
                up.send_request(req)
                flush_ws(remote,up)
                deadline=time.monotonic()+20
                while True:
                    remote.settimeout(max(.01,deadline-time.monotonic()))
                    data=remote.recv(65536)
                    if not data or time.monotonic()>deadline: return self.send_error(426)
                    up.receive_data(data)
                    events=up.events_received()
                    if events or up.handshake_exc: break
                if not events or not isinstance(events[0],Response) or up.state is not OPEN:
                    return self.send_error(426)
                state=events[0].headers.get_all('x-codex-turn-state')
                if len(state)==1 and re.fullmatch(r'[ -~]{1,4096}',state[0]):
                    answer.headers['x-codex-turn-state']=state[0]
                down.send_response(answer)
                started=True
                flush_ws(self.request,down)
                # HTTP parsing was performed by BaseHTTPRequestHandler. Start directly at frame parsing.
                down=ServerProtocol(state=OPEN,max_size=LIMIT)
                remote.settimeout(60)
                relay_ws(self.request,down,remote,up,events[1:],self.permit)
        except meter.Denied:
            if not started: self.send_error(429)
        except (OSError,ValueError,http.client.HTTPException):
            if not started: self.send_error(502)
    def log_message(self,*args): pass
    def setup(self):
        self.permit=self.server.admit(self.request)
        self.request.settimeout(60)
        super().setup()
    def send_error(self,code,*args,**kwargs):
        super().send_error(code)
    def do_POST(self):
        if not self.server.key or not self.permit: return self.send_error(503)
        if (self.path not in ('/v1/responses','/v1/responses/compact') or
                self.request_version not in ('HTTP/1.0','HTTP/1.1') or
                self.requestline!='POST '+self.path+' '+self.request_version):
            return self.send_error(403)
        lengths=self.headers.get_all('Content-Length',[])
        if ('Transfer-Encoding' in self.headers or len(lengths)!=1 or
            not re.fullmatch('[0-9]{1,9}',lengths[0]) or not 0<int(lengths[0])<=LIMIT):
            return self.send_error(400)
        body=self.rfile.read(int(lengths[0]))
        if len(body)!=int(lengths[0]): return self.send_error(400)
        headers={'Authorization':'Bearer '+self.server.key,'Content-Type':'application/json',
                 'Accept':'text/event-stream, application/json','Accept-Encoding':'identity'}
        for name in ('Content-Encoding','OpenAI-Beta','session_id','originator','User-Agent','x-client-request-id'):
            v=self.headers.get(name,'')
            if v and re.fullmatch(r'[ -~]{1,512}',v): headers[name]=v
        # TLS is already established by connect(). Disable implicit reconnection.
        upstream=http.client.HTTPSConnection(HOST,443,timeout=600)
        upstream.auto_open=0
        started=False
        try:
            def charge():
                self.permit.track(upstream.sock)
                self.permit.reserve('http')
                self.permit.transfer(HOST,True,len(body))
            r=resilience.post(upstream,lambda:connect(self.server.route,HOST,True),self.path,body,headers,
                              reserve=charge)
            if 300<=r.status<400: return self.send_error(502)
            self.send_response(r.status)
            retry=r.getheader('Retry-After','')
            if r.status in (429,502,503) and re.fullmatch('[a-zA-Z0-9 ,:]{1,64}',retry):
                self.send_header('Retry-After',retry)
            self.send_header('Content-Type','text/event-stream' if r.getheader('Content-Type','').lower().startswith('text/event-stream') else 'application/json')
            self.send_header('Connection','close')
            self.end_headers()
            started=True
            reports=meter.Reports(self.permit,r.getheader('Content-Type','').lower().startswith('text/event-stream'))
            while chunk:=r.read1(65536):
                self.permit.transfer(HOST,False,len(chunk))
                reports.push(chunk)
                self.wfile.write(chunk)
            reports.push(b'',True)
        except meter.Denied:
            if not started: self.send_error(429)
        except (OSError,ValueError,http.client.HTTPException):
            if not started: self.send_error(502)
        finally: upstream.close()

import ipaddress, select, contextlib

import signal, warnings

def candidates():
    for k in ('https_proxy','HTTPS_PROXY','all_proxy','ALL_PROXY','http_proxy','HTTP_PROXY'):
        with contextlib.suppress(ValueError):
            yield endpoint(os.getenv(k,''))
    def setting(section,key):
        return subprocess.check_output(['/usr/bin/gsettings','get','org.gnome.system.proxy'+section,key],
            timeout=2,stderr=subprocess.DEVNULL,text=True,cwd='/').strip().strip("'")
    with contextlib.suppress(OSError,subprocess.SubprocessError,ValueError):
        if setting('','mode')=='manual':
            for section in ('.https','.http','.socks'):
                scheme='socks5h' if section=='.socks' else 'http'
                with contextlib.suppress(ValueError):
                    yield endpoint(scheme+'://'+setting(section,'host')+':'+setting(section,'port'))
    yield endpoint('http://127.0.0.1:7890')

def policy(args,ap):
    path=Path(args.config).expanduser().absolute() if args.config else settings.location()
    if args.init_config:
        if args.config: ap.error('只创建默认配置')
        try: settings.initialize()
        except ValueError as e: ap.error(str(e))
        print('已创建',path)
        sys.exit(0)
    try:
        cfg,_=settings.load(path)
        allowed=settings.allowed(cfg)
        args.disk=quota.settings(cfg['disk'],getattr(args,'disk_mib',None))
        args.budget=cfg['budget']
        p,r,s=cfg['proxy'],cfg['routing'],cfg['resources']
    except (OSError,ValueError):
        ap.error('配置缺失、权限不安全或字段无效，请检查 network.toml')
    print('HTTPS 443',', '.join(sorted(allowed)) or '仅 API',flush=True)
    print('代理',p,'分流',r,'资源',s,flush=True)
    print('预算',args.budget,'磁盘',args.disk,flush=True)
    return allowed,p,r,s

def exact(sock,n):
    # A timeout-mode socket can return a short read even with MSG_WAITALL.
    data=bytearray()
    deadline=time.monotonic()+8
    while len(data)<n:
        part=sock.recv(n-len(data))
        if not part or time.monotonic()>deadline: raise OSError('代理握手不完整')
        data.extend(part)
    return bytes(data)

def tunnel(ep,target):
    scheme,label,port=ep
    sock=socket.create_connection(('127.0.0.1',port),8)
    try:
        if scheme.startswith('socks'):
            # RFC 1928, no authentication, CONNECT only.
            sock.sendall(b'\x05\x01\x00')
            if exact(sock,2)!=b'\x05\x00': raise OSError()
            addr=(b'\x01'+socket.inet_aton(target) if target[-1].isdigit()
                  else bytes([3,len(target)])+target.encode('ascii'))
            sock.sendall(b'\x05\x01\x00'+addr+b'\x01\xbb')
            reply=exact(sock,4)
            if reply[:3]!=b'\x05\x00\x00': raise OSError()
            size={1:4,4:16}.get(reply[3])
            if reply[3]==3: size=exact(sock,1)[0]
            if not size: raise OSError()
            exact(sock,size+2)
        else:
            if scheme=='https': sock=tls(sock,label)
            conn=http.client.HTTPConnection('127.0.0.1',port,timeout=8)
            conn.set_tunnel(target,443)
            conn.sock=sock
            conn._tunnel()
            conn.sock=None
        return sock
    except BaseException:
        sock.close()
        raise

def tls(sock,name):
    ctx=ssl.create_default_context(cafile='/etc/ssl/certs/ca-certificates.crt')
    if isinstance(sock,ssl.SSLSocket):
        from urllib3.util.ssltransport import SSLTransport
        return SSLTransport(sock,ctx,server_hostname=name)
    return ctx.wrap_socket(sock,server_hostname=name)

def connect(route,name,secure=False,checked=None):
    ep,remote=route
    targets=[name] if ep and remote else (checked or addresses(name))[:3]
    for target in targets:
        sock=None
        try:
            sock=tunnel(ep,target) if ep else socket.create_connection((target,443),8)
            return tls(sock,name) if secure else sock
        except (OSError,http.client.HTTPException) as exc:
            if sock: sock.close()
            if isinstance(exc,ssl.SSLCertVerificationError) or target==targets[-1]:
                raise
    raise OSError('连接失败')

def choose(p,mode,name):
    mode=p['mode'] if mode=='auto' else mode
    options=[] if mode=='direct' else ([endpoint(p['url'])] if p['url'] else list(dict.fromkeys(candidates())))
    if mode=='direct' or (mode=='auto' and p['fallback_direct']): options.append(None)
    reason='无可用代理'
    for ep in options:
        route=(ep,p['remote_dns'])
        for attempt in range(3):
            try:
                with connect(route,name,True): pass
            except ssl.SSLCertVerificationError:
                fail(name+' TLS 证书验证失败，已停止')
            except (TimeoutError,ssl.SSLEOFError,ConnectionResetError,http.client.RemoteDisconnected) as exc:
                reason='连接超时' if isinstance(exc,TimeoutError) else '连接提前中断'
                if attempt==2: break
                print(f'{name} {reason}，沿原路径重试 {attempt+1}/2',file=sys.stderr,flush=True)
                time.sleep(0.5*(attempt+1))
                continue
            except (OSError,ValueError,http.client.HTTPException,ImportError) as exc:
                reason=type(exc).__name__
                break
            print(name,ep or 'direct','代理解析' if ep and route[1] else '本地解析', 'TLS OK',flush=True)
            return route
    fail(name+' TLS 探测失败，未找到符合策略的路径（'+reason+'）')

def addresses(name):
    # Absolute DNS query; connect to the verified numeric result without a second lookup.
    records=socket.getaddrinfo(name+'.',443,socket.AF_INET,socket.SOCK_STREAM)
    ips=list(dict.fromkeys(r[4][0] for r in records))
    for item in ips:
        ip=ipaddress.IPv4Address(item)
        if not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_loopback or ip.is_link_local:
            raise ValueError('non-public destination')
    if not ips: raise OSError('no IPv4')
    return ips

def hello(client,name):
    # Parse only the TLS ClientHello with OpenSSL. Never send a server certificate.
    incoming=ssl.MemoryBIO()
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    matched=[]
    def inspect(obj,sni,context):
        matched.append(bool(sni and sni.lower()==name))
        return ssl.ALERT_DESCRIPTION_ACCESS_DENIED
    ctx.sni_callback=inspect
    parser=ctx.wrap_bio(incoming,ssl.MemoryBIO(),server_side=True)
    buf=bytearray()
    while len(buf)<65536:
        data=client.recv(8192)
        if not data: break
        buf.extend(data)
        incoming.write(data)
        try: parser.do_handshake()
        except ssl.SSLWantReadError: continue
        except ssl.SSLError: pass
        if matched==[True]: return bytes(buf)
        break
    raise ValueError('TLS SNI mismatch')

class Web(http.server.BaseHTTPRequestHandler):
    def do_GET(self): self.send_error(403)
    do_POST=do_GET
    def send_error(self,code,*args,**kwargs): super().send_error(code)
    rbufsize=0
    def log_message(self,*a): pass
    def setup(self):
        self.permit=self.server.admit(self.request)
        self.request.settimeout(15)
        super().setup()
    def do_CONNECT(self):
        try:
            label,port=self.path.rsplit(':',1)
            name=domain(label)
            if port!='443' or name not in self.server.allowed: raise ValueError()
            if not self.permit and not self.server.diagnostic: raise ValueError()
            checked=None if all(self.server.route) else addresses(name)
        except ValueError: return self.send_error(403)
        except OSError: return self.send_error(502)
        self.send_response_only(200,'Connection Established')
        self.end_headers()
        try:
            first=hello(self.request,name)
            upstream=connect(self.server.route,name,checked=checked)
            with upstream:
                upstream.settimeout(60)
                self.request.settimeout(60)
                if self.permit:
                    self.permit.track(upstream)
                    self.permit.transfer(name,True,len(first))
                upstream.sendall(first)
                while True:
                    ready=[upstream] if tls_pending(upstream) else select.select([self.request,upstream],[],[],300)[0]
                    if not ready: return
                    for source in ready:
                        chunk=source.recv(65536)
                        if not chunk: return
                        if self.permit: self.permit.transfer(name,source is self.request,len(chunk))
                        (upstream if source is self.request else self.request).sendall(chunk)
        except (OSError,ValueError,http.client.HTTPException,meter.Denied): return

class Gateway(socketserver.ThreadingMixIn,socketserver.UnixStreamServer):
    daemon_threads=True
    def __init__(self,path,key,allowed=()):
        self.route=(None,False)
        self.permit=None
        self.allowed=frozenset(allowed)
        self.key=key
        self.slots=threading.BoundedSemaphore(6)
        self.diagnostic=False
        self.worker=None
        self.pending={}
        self.lock=threading.Lock()
        super().__init__(path,Web if allowed else Relay)
    def start(self):
        self.worker=threading.Thread(target=self.serve_forever,args=(.1,),daemon=True)
        self.worker.start()
    def server_close(self):
        if self.worker and self.worker.is_alive():
            self.shutdown()
            self.worker.join(2)
        self.key=''
        super().server_close()
    def admit(self,client):
        with self.lock: permit=self.pending.pop(client,None)
        if permit: permit.track(client)
        return permit
    def process_request(self,s,a):
        if not self.slots.acquire(False): return self.shutdown_request(s)
        # Bind the client to the admission round, even if handler dispatch is delayed.
        with self.lock: self.pending[s]=self.permit
        try: super().process_request(s,a)
        except BaseException:
            with self.lock: self.pending.pop(s,None)
            self.slots.release()
            raise
    def process_request_thread(self,s,a):
        try: super().process_request_thread(s,a)
        finally: self.slots.release()
    def handle_error(self,*args): pass

# This code runs inside the namespace. It never receives the real key.
from importlib.resources import files
INNER=files('pirten_native').joinpath('inner.py').read_text(encoding='utf8')


def fail(msg): raise SystemExit('拒绝启动：'+msg)
def binary():
    p=shutil.which('codex',path=str(Path.home()/'.local/bin')+':/usr/local/bin:/usr/bin')
    if not p: fail('找不到 Codex，请先安装官方 Codex CLI')
    p=Path(p).resolve(strict=True)
    def elf(f):
        if not f.is_file() or not os.access(f,os.X_OK): return False
        with f.open('rb') as stream: return stream.read(4)==b'\x7fELF'
    if elf(p): return p
    target=platform.machine()+'-unknown-linux-musl'
    pkg=p.parent.parent
    for d in (pkg,pkg/'node_modules/@openai/codex-linux-x64',
              pkg/'node_modules/@openai/codex-linux-arm64',
              pkg.parent/'codex-linux-x64',pkg.parent/'codex-linux-arm64'):
        f=d/'vendor'/target/'bin/codex'
        if elf(f): return f.resolve()
        f=d/'vendor'/target/'codex/codex'
        if elf(f): return f.resolve()
    fail('无法定位 Codex ELF。将官方独立二进制命名为 codex 并放在 PATH 首位。')

def validate(src):
    home=Path.home().resolve()
    if src==home or src in home.parents or len(src.parts)<3 or not src.is_dir():
        fail('请指定独立项目目录')
    if src.parts[1]=='home' and (not src.is_relative_to(home) or len(src.parts)<4): fail('不能选择其他用户目录')
    if src.parts[1] in 'etc boot dev proc sys run var root usr lib lib64 bin sbin'.split():
        fail('系统路径不可用')
    if src.is_relative_to(home):
        rel=src.relative_to(home)
        if any(part.startswith('.') for part in rel.parts) or (len(rel.parts)==1 and rel.name in
             'Desktop Downloads Documents Pictures Videos Music Public 桌面 下载 文档 图片 视频 音乐 公共'.split()):
            fail('不能选择个人目录或隐藏配置目录')
    if any(workspace.skip(part.lower()) for part in src.parts):
        fail('不可选择敏感目录')
    if src.parts[1] in ('media','mnt') and (len(src.parts)<(5 if src.parts[1]=='media' else 4) or os.path.ismount(src)):
        fail('不能选择磁盘根目录')

def snapshot(src,dst,recovery=False):
    # Copy regular files only. Reject nested mounts, avoid following links.
    skipped=total=count=0
    mounts={re.sub(r'\\([0-7]{3})',lambda m:chr(int(m[1],8)),l.split()[4])
            for l in Path('/proc/self/mountinfo').read_text().splitlines()}
    def abort(err): raise err
    for base,dirs,files,fd in os.fwalk(src,follow_symlinks=False,onerror=abort):
        out=dst/Path(base).relative_to(src)
        dirnames=set(dirs)
        for name in dirs.copy()+files:
            st=os.stat(name,dir_fd=fd,follow_symlinks=False)
            low=name.lower()
            if (workspace.skip(low)
                or os.path.join(base,name) in mounts or stat.S_ISLNK(st.st_mode)
                or (name not in dirnames and (not stat.S_ISREG(st.st_mode) or st.st_nlink!=1))):
                if name in dirnames: dirs.remove(name)
                skipped+=1
                continue
            count+=1
            if count>100000: fail('副本超过十万项')
            if name in dirnames:
                (out/name).mkdir()
                continue
            total+=st.st_size
            if total>2*1024**3: fail('副本超过 2 GiB，请缩小工作目录')
            with os.fdopen(os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd),'rb') as i:
                if os.fstat(i.fileno()).st_nlink!=1 or not os.path.samestat(st,os.fstat(i.fileno())): fail('复制时文件发生变化')
                with (out/name).open('xb') as o:
                    left=st.st_size
                    while left:
                        chunk=i.read(min(left,1048576))
                        if not chunk: fail('复制时文件缩短')
                        o.write(chunk)
                        left-=len(chunk)
                    if i.read(1): fail('复制时文件增长')
            if st.st_mode&0o111: (out/name).chmod(0o700)
    if recovery: return
    print('复制 %d 项，跳过 %d 项（含目录）。过滤无法识别所有秘密。'%(count,skipped),flush=True)

def make_copy(src,root):
    work=Path(tempfile.mkdtemp(prefix='project-',dir=root))
    try: snapshot(src,work)
    except BaseException:
        shutil.rmtree(work)
        raise
    print('保留的可写副本：',work,flush=True)
    return work

def command(tool,work,run,check):
    args=[BW,'--unshare-user','--unshare-pid','--unshare-ipc','--unshare-uts',
          '--unshare-net','--cap-drop','ALL',
          '--die-with-parent','--new-session','--hostname','pirten','--clearenv',
          '--proc','/proc','--dev','/dev','--size','536870912','--tmpfs','/tmp',
          '--size','268435456','--perms','0700','--tmpfs','/home/agent','--dir','/etc']
    def ro(a,b): args.extend(['--ro-bind',str(a),str(b)])
    for name in ('bin','lib/x86_64-linux-gnu','lib/cargo/bin/coreutils','lib/gcc/x86_64-linux-gnu','libexec/gcc/x86_64-linux-gnu','lib/git-core','lib/python3','lib/python3.14','lib/rust-1.93','lib/rustlib','lib/locale','include','share/rustc','share/rustc-1.93','share/git-core','share/zoneinfo','share/terminfo','share/locale','share/ca-certificates','share/cmake','share/pkgconfig','share/go'):
        path=Path('/usr')/name
        if path.is_dir(): ro(path,path)
        if name in ('bin','lib','lib64','sbin') and path.is_dir():
            args.extend(['--symlink','usr/'+name,'/'+name])
    args.extend(['--symlink','usr/lib','/lib','--symlink','/usr/lib/x86_64-linux-gnu/ld-linux-x86-64.so.2','/lib64/ld-linux-x86-64.so.2'])
    for f in ('ld.so.cache','ssl/certs/ca-certificates.crt'):
        if Path('/etc',f).is_file(): ro('/etc/'+f,'/etc/'+f)
    for f in ('passwd','group','hosts','nsswitch.conf'):
        ro(run/f,'/etc/'+f)
    ro('/usr/local/bin/node','/tools/node')
    ro('/usr/local/lib/node_modules/npm','/tools/npm-lib')
    args.extend(['--symlink','npm-lib/bin/npm-cli.js','/tools/npm','--symlink','npm-lib/bin/npx-cli.js','/tools/npx',
                 '--symlink','/usr/bin/python3','/tools/python','--symlink','/usr/bin/gcc','/tools/cc'])
    for item in ('bin','src','pkg','lib','go.env','VERSION'):
        ro('/snap/go/current/'+item,'/tools/go/'+item)
    rust_tools=toolchain.validate()
    for name in ('rustfmt','cargo-fmt','clippy-driver','cargo-clippy'):
        ro(rust_tools/name,'/tools/'+name)
    ro(tool,'/tools/codex')
    for name in ('codex-exec-server','codex-code-mode-host'):
        f=tool.parent/name
        if f.is_file() and not f.is_symlink() and os.access(f,os.X_OK): ro(f,'/tools/'+name)
    if (run/'web.sock').exists(): ro(run/'web.sock','/run/pirten/web.sock')
    ro(run/'api.sock','/run/pirten/api.sock')
    args.extend(['--bind',str(work),'/workspace','--chdir','/workspace','--remount-ro','/'])
    for k,v in dict(PATH='/tools:/tools/go/bin:/usr/bin:/bin',GOPATH='/tmp/gopath',GOCACHE='/tmp/gocache',npm_config_update_notifier='false',npm_config_cache='/tmp/npm',CARGO_HOME='/tmp/cargo',GOROOT='/tools/go',GOPROXY='https://proxy.golang.org',SSL_CERT_FILE='/etc/ssl/certs/ca-certificates.crt',GIT_SSL_CAINFO='/etc/ssl/certs/ca-certificates.crt',CURL_CA_BUNDLE='/etc/ssl/certs/ca-certificates.crt',HOME='/home/agent',USER='agent',LOGNAME='agent',
                    CODEX_HOME='/home/agent/.codex',LANG='C.UTF-8',TERM='xterm-256color',
                    SHELL='/bin/bash',TMPDIR='/tmp',GIT_CONFIG_NOSYSTEM='1').items():
        args.extend(['--setenv',k,v])
    return args+['/usr/bin/python3','-I','-c',INNER,check]

def terminate(*args): raise KeyboardInterrupt()
def verify_resume(src):
    root=src.lstat()
    if (not stat.S_ISDIR(root.st_mode) or root.st_uid!=os.getuid() or
            root.st_mode&0o077 or src!=src.resolve()): fail('副本权限异常')
    for line in Path('/proc/self/mountinfo').read_text().splitlines():
        if Path(re.sub(r'\\([0-7]{3})',lambda m:chr(int(m[1],8)),line.split()[4])).is_relative_to(src): fail('副本中存在挂载点')
    # Cargo gives a build artifact multiple names. Every name must be
    # accounted for in this copy's target tree, including incremental builds.
    target=src/'clashtui'/'target'
    links={}
    symlinks={}
    for base,dirs,files,fd in os.fwalk(src,follow_symlinks=False,onerror=lambda e: fail('副本检查失败')):
        parent=os.fstat(fd)
        for name in files+dirs:
            st=os.stat(name,dir_fd=fd,follow_symlinks=False)
            if st.st_dev!=root.st_dev or st.st_uid!=os.getuid():
                fail('副本内存在外部挂载或非本人文件')
            if workspace.protected(name.lower()):
                fail('副本内含凭据文件名或可覆盖启动设置的配置，请在宿主核实')
            if stat.S_ISLNK(st.st_mode):
                key=(Path(base)/name).relative_to(src).parts
                symlinks[key]=os.readlink(name,dir_fd=fd)
                continue
            if stat.S_ISDIR(st.st_mode): continue
            if not stat.S_ISREG(st.st_mode): fail('副本包含特殊文件')
            if st.st_nlink==1: continue
            if not Path(base).is_relative_to(target) or st.st_uid!=os.getuid():
                fail('副本含非 Cargo 构建目录内的硬链接或文件归属异常')
            expected,names=links.setdefault((st.st_dev,st.st_ino),(st.st_nlink,set()))
            if expected!=st.st_nlink: fail('检查时硬链接发生变化')
            names.add((parent.st_dev,parent.st_ino,name))
    workspace.check_links(symlinks)
    if any(len(names)!=expected for expected,names in links.values()):
        fail('Cargo 构建产物存在未能在副本内核实的硬链接')

def read_key():
    warnings.simplefilter('error',getpass.GetPassWarning)
    value=getpass.getpass('Pirten API Key（隐藏输入）：')
    if not re.fullmatch('[!-~]{1,512}',value): fail('密钥格式异常')
    return value

def keyring(action,value=None):
    # Host only. Use a fixed, dedicated schema and never search by label.
    try:
        import gi
        gi.require_version('Secret','1')
        from gi.repository import Secret,Gio
    except (ImportError,ValueError):
        raise RuntimeError('密钥环组件不可用') from None
    cancel=Gio.Cancellable()
    timer=threading.Timer(30,cancel.cancel)
    timer.daemon=True
    timer.start()
    try:
        service=Secret.Service.get_sync(Secret.ServiceFlags.NONE,cancel)
        collection=Secret.Collection.for_alias_sync(service,'default',Secret.CollectionFlags.NONE,cancel)
        if not collection or collection.get_locked() or collection.get_object_path().endswith('/session'):
            raise RuntimeError()
        schema=Secret.Schema.new('com.pirten.Native.Codex',Secret.SchemaFlags.NONE,
                                 {'endpoint':Secret.SchemaAttributeType.STRING})
        attrs={'endpoint':'https://api.pirten.com/v1'}
        if action=='save':
            if not Secret.password_store_sync(schema,attrs,collection.get_object_path(),
                                              'Pirten Native · Codex API Key',value,cancel):
                raise RuntimeError()
            print('已保存到桌面密钥环。',flush=True)
        elif action=='forget':
            changed=Secret.password_clear_sync(schema,attrs,cancel)
            print('已删除保存的 Pirten 密钥。' if changed else '未找到可删除的 Pirten 密钥。')
        elif action=='lookup':
            return Secret.password_lookup_sync(schema,attrs,cancel)
        else: raise ValueError()
    except Exception:
        raise RuntimeError('桌面密钥环不可用、已锁定或操作失败') from None
    finally:
        timer.cancel()

def session_key(ask):
    if ask: return read_key()
    try: saved=keyring('lookup')
    except RuntimeError:
        print('密钥环不可用，本次仅手动输入，不保存。',file=sys.stderr)
        return read_key()
    if saved is not None:
        if not re.fullmatch('[!-~]{1,512}',saved): fail('已保存密钥格式异常，请用 --save-key 更新')
        print('使用桌面密钥环中的 Pirten 密钥。',flush=True)
        return saved
    value=read_key()
    if input('保存到宿主桌面密钥环，供以后所有 Pirten 副本使用？[y/N] ').strip().lower() in ('y','yes'):
        try: keyring('save',value)
        except RuntimeError: print('密钥环保存失败，仅本次使用。',file=sys.stderr)
    return value

def last_workspace(root,state):
    hint='请用 --resume --workspace 指定已有副本，或用 --workspace 创建副本'
    try:
        with os.fdopen(os.open(state,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),'rb') as stream:
            st=os.fstat(stream.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_uid!=os.getuid() or st.st_mode&0o077 or st.st_nlink!=1:
                fail('上次副本记录权限异常')
            data=stream.read(128)
    except FileNotFoundError:
        fail('没有上次副本记录，'+hint)
    if not re.fullmatch(rb'project-[a-z0-9_]{8}\n',data):
        fail('上次副本记录无效，'+hint)
    work=root/data[:-1].decode('ascii')
    if work.is_symlink() or not work.is_dir():
        fail('上次副本不存在或为链接，'+hint)
    return work

def remember_workspace(state,work):
    tmp=None
    try:
        with tempfile.NamedTemporaryFile(dir=state.parent,delete=False) as stream:
            tmp=Path(stream.name)
            stream.write((work.name+'\n').encode('ascii'))
        tmp.replace(state)
    except OSError:
        print('无法保存上次副本记录，请保留本次副本路径。',file=sys.stderr)
    finally:
        if tmp is not None:
            with contextlib.suppress(OSError): tmp.unlink()

from .tui import Panel, preview

def run_milestone(args,clean,goal,limit,directory,state,restricted,agents,plain,hide,resuming=False,job=None,guard=None,auditors=0):
    # Model previews are terminal-only. Persistent logs use fixed labels.
    labels={'work':'开发与验证','review':'复核验收证据'}
    messages={'spawn_unknown':'创建调用结束，未确认成功','spawn':'正在创建子 Agent','created':'子 Agent 已创建','waiting':'等待子 Agent',
        'send':'向子 Agent 发送消息','close':'关闭子 Agent','collab':'Agent 协作事件',
        'child_done':'子 Agent 完成','child_error':'子任务或协作调用失败','thread.started':'Codex 会话已启动','turn.started':'已提交任务，等待模型',
        'turn.completed':'本轮模型响应结束','message':'收到模型消息','tool':'调用工具','shell':'执行 Shell 命令',
        'cmdok':'命令成功','cmdend':'命令结束','cmderr':'命令返回非零，等待模型处理',
        'auth':'请求被拒绝，请检查认证与权限','policy':'请求内容或参数被拒绝',
        'quota':'请检查限流或额度','slow':'请求超时','transport':'连接异常或重试',
        'config':'请检查 CLI 参数或配置','failed':'Codex 报告错误','verified':'收到复核完成信号'}
    for cmd in ('test','build','check','clippy','fmt','fetch'): messages['cargo.'+cmd]='运行 cargo '+cmd
    errors={20:'需要用户决策或存在阻塞，请检查 HANDOFF.md',21:'Codex 执行失败，请检查上方错误类别',
            22:'未收到有效的结构化结果',23:'单轮超过 60 分钟',
            24:'交接记录缺失、重复或不安全',25:'里程碑为空',26:'已达到本次会话上限，未完成复核'}
    level='workspace-write' if restricted else 'danger-full-access'
    logs=state.parent/'loop-logs'
    logs.mkdir(mode=0o700,exist_ok=True)
    if logs.is_symlink() or logs.stat().st_uid!=os.getuid() or logs.stat().st_mode&0o077: fail('日志目录权限异常')
    journal=state.parent/(directory.name+'.session.json')
    history=checkpoint.History(state.parent,directory)
    verify_resume(directory)
    if resuming:
        progress=session.load(journal,directory)
        if progress['goal']!=goal or progress['agents']!=agents or progress['restricted']!=restricted:
            fail('续跑参数已改变')
        if limit is not None and limit<=progress['used']: fail('原预算已用完，可显式提高 --max-rounds')
        head=history.save('resume',snapshot)
        if head!=progress['head']:
            print('检测到上次检查点后有文件变化，先回到开发验证阶段。')
            progress.update(review=False,head=head,stale=0,recent=[])
        if progress.get('stale')==3: progress.update(stale=0,recent=[])
        before=session.digest(directory)
        if before and before not in progress['seen']: progress['seen'].append(before)
        progress['limit']=0 if limit is None else limit
        progress['unlimited']=limit is None
    else:
        progress=session.start(journal,directory,goal,limit,restricted,agents,history.save('baseline',snapshot))
    if guard:
        progress['auditors']=auditors
        guard.begin(progress)
        session.write(journal,progress)
    remember_workspace(state,directory)
    started=time.monotonic()
    with tempfile.NamedTemporaryFile('w',encoding='utf8',prefix=time.strftime('%Y%m%d-%H%M%S-'),
                                     suffix='.log',dir=logs,delete=False) as log, contextlib.ExitStack() as ui:
        print('脱敏日志：',log.name,flush=True)
        panel=ui.enter_context(Panel(plain,agents,limit,level,auditors))
        if job: job.log=Path(log.name).name
        panel.current=directory.name+(' · 隐藏正文' if hide else ' · 显示摘要')
        panel.disk=directory
        panel.checkpoints.append(' 起点 '+progress['head'][:12])
        count=progress["used"]
        def show(text):
            elapsed=int(time.monotonic()-started)
            round_text='∞' if limit is None else str(limit)
            line=f'[{elapsed//3600:02d}:{elapsed//60%60:02d}:{elapsed%60:02d}] {panel.count or count}/{round_text}  {text}'
            panel.add(line)
            if log.tell()<2097152:
                print(line,file=log,flush=True)
        show('GPT-6.3 Astra High · '+level+' · Bubblewrap · Ctrl+C 停止')
        panel.set_agent('main','主 Agent','等待','等待首轮任务')
        if guard:
            panel.ledger=guard.ledger
            panel.volume=guard.disk
            show(guard.ledger.summary())
            show('工作卷上限 %d MiB'%guard.disk['workspace_mib'] if guard.disk['workspace_mib'] else '工作副本直写 · 剩余空间警戒')
        while limit is None or count<limit:
            if guard and guard.ledger.reached():
                show('累计 API 预算已达上限，已停止（状态 29）')
                return 29
            panel.boundary()
            if job:
                job.boundary()
                job.round=count+1
                job.update('运行中')
            phase='review' if progress['review'] else 'work'
            progress['used']=count+1
            session.write(journal,progress)
            round_started=time.monotonic()
            reports=[]
            veto=False
            if phase=='review' and auditors:
                code,reports,veto=reviewers.run(args,clean,guard,count+1,auditors,goal,panel,show,hide)
                if code:
                    show('只读审查未完成，已停止（状态 '+str(code)+'）')
                    return code
            command_args=args.copy()
            unit=None
            if args[0]=='/usr/bin/systemd-run':
                unit='pirten-'+os.urandom(8).hex()
                command_args.insert(1,'--unit='+unit)
            with runtime.process(guard,command_args+[str(limit or 0),level,str(agents),'hide' if hide else 'show',str(count+1),phase],count+1,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL,env=clean,cwd='/',close_fds=True,bufsize=0) as child:
                try:
                    panel.pid=(child.pid,unit)
                    message=goal+'\n'
                    if reports: message+=json.dumps(reports,ensure_ascii=False)+'\n'
                    with memoryview(message.encode()) as view:
                        sent=0
                        while sent<len(view): sent+=child.stdin.write(view[sent:])
                    child.stdin.close()
                    last=None
                    buf=b''
                    since=round_started
                    last_event=since
                    while True:
                        now=time.monotonic()
                        if now-since>3660:
                            show('轮次超时，正在终止')
                            raise subprocess.TimeoutExpired('loop',3660)
                        if not panel.ready(child.stdout):
                            show(f'沙盒仍运行，距上次事件 {int(time.monotonic()-last_event)} 秒')
                            continue
                        chunk=os.read(child.stdout.fileno(),4096)
                        if not chunk: break
                        buf+=chunk
                        while b'\n' in buf:
                            raw,buf=buf.split(b'\n',1)
                            if len(raw)>12400: fail('事件过长')
                            token=raw.decode('ascii','replace')
                            last_event=time.monotonic()
                            if last in ('verified','next_work','next_review'): fail('复核完成后收到异常事件')
                            panel.last=last_event
                            if re.fullmatch('usage:[0-9]{1,12}:[0-9]{1,12}',token):
                                incoming,outgoing=map(int,token.split(':')[1:])
                                a,b=panel.tokens or (0,0)
                                panel.tokens=(a+incoming,b+outgoing)
                                continue
                            if token.startswith('say:'):
                                if hide: continue
                                try:
                                    _,role,payload=token.split(':',2)
                                    speaker={'main':'主 Agent','child':'子 Agent','summary':'主 Agent 转述','evidence':'本轮结论'}[role]
                                    body=preview(json.loads(payload))
                                except (KeyError,ValueError,RecursionError): continue
                                if body: panel.add(f'  › {count}/{limit} {speaker}  {body}',True)
                                continue
                            if token in labels:
                                if last or token!=phase or count>=limit: fail('轮次异常')
                                count+=1
                                panel.phase=labels[token]
                                panel.set_agent('main','主 Agent','运行中',labels[token])
                                panel.count=count
                                panel.spawn=panel.done=len(reports)
                                panel.commands=0
                                last=token
                                show('── '+labels[token]+' ──')
                            elif token in ('next_work','next_review'):
                                if last not in labels or (token=='next_review' and last=='review'): fail('阶段异常')
                                last=token
                            elif token=='verified':
                                if last!='review': fail('缺少复核轮次')
                                last=token
                                show(messages[token])
                            elif token in messages:
                                if token=='created':
                                    panel.spawn+=1
                                    name='child-'+str(panel.spawn)
                                    panel.set_agent(name,'开发子 Agent','运行中','已创建')
                                if token=='child_done':
                                    panel.done+=1
                                    for name,item in panel.agent_state.items():
                                        if item['role']=='开发子 Agent' and item['status']=='运行中':
                                            panel.set_agent(name,'开发子 Agent','完成','收到完成事件')
                                            break
                                if token=='child_error':
                                    for name,item in panel.agent_state.items():
                                        if item['role']=='开发子 Agent' and item['status']=='运行中':
                                            panel.set_agent(name,'开发子 Agent','失败','协作调用失败')
                                            break
                                if token in ('cmderr','auth','policy','quota','slow','transport','config','failed'):
                                    panel.set_agent('main','主 Agent','失败',messages[token])
                                if token=='shell' or token.startswith('cargo.'): panel.commands+=1
                                if token=='shell': panel.set_agent('main','主 Agent','运行中','执行 Shell 命令')
                                elif token.startswith('cargo.'): panel.set_agent('main','主 Agent','运行中',messages[token])
                                show(messages[token])
                            elif re.fullmatch('files:[0-9]{1,5}',token): show('补丁涉及文件数 '+token[6:])
                            elif re.fullmatch('exit:-?[0-9]{1,3}',token): show('Codex 退出码 '+token[5:])
                            else: fail('自动模式收到未知事件')
                        if len(buf)>12400: fail('自动模式输出过长')
                    code=child.wait(timeout=10)
                    if guard:
                        show(guard.ledger.summary())
                        if guard.stop_code==30:
                            show('剩余磁盘空间低于警戒值（状态 30）')
                            return 30
                        if guard.stop_code or guard.ledger.failure.is_set() or guard.ledger.active.denied.is_set():
                            show('预算耗尽或无法持久化计数，已停止（状态 29）')
                            return 29
                    if code or last not in ('next_work','next_review','verified') or buf:
                        if code == 20:
                            panel.status_code = 20
                            try:
                                handoff = (directory/'HANDOFF.md').read_text(encoding='utf8', errors='replace')
                                panel.blocker = preview(handoff[-1200:]) or 'HANDOFF.md 为空'
                            except OSError:
                                panel.blocker = '未找到可读取的 HANDOFF.md'
                            panel.page = 8
                        show('自动模式停止，'+errors.get(code,'沙盒异常退出或未确认完成')+f'（状态 {code}）')
                        return code or 1
                except BaseException:
                    child.terminate()
                    try: child.wait(timeout=3)
                    except subprocess.TimeoutExpired: child.kill()
                    show('运行已中止')
                    raise
            verify_resume(directory)
            after=session.digest(directory)
            if not after or after in progress['seen']:
                show(errors[24])
                return 24
            progress['seen'].append(after)
            prior=progress['head']
            progress['head']=history.save(f'round {count} {phase}',snapshot)
            stats=history.git('diff','--no-ext-diff','--shortstat',prior,progress['head'])
            panel.checkpoints.append(f" {count} · {progress['head'][:12]} · {stats or '无差异'}")
            show('宿主检查点 '+progress['head'][:12])
            if last=='verified' and veto:
                show('独立审查发现缺口，返回开发阶段')
                last='next_work'
            if last=='verified':
                journal.unlink()
                show('里程碑复核结束')
                return 0
            progress['review']=last=='next_review'
            stuck=resilience.stalled(history,progress,prior)
            session.write(journal,progress)
            if stuck and not progress['review']:
                show('连续三轮未发现新的有效文件状态，已暂停。核实交接后可手动续跑（状态 27）')
                return 27
        show(errors[26])
        return 26



from . import checkpoint, session, resilience, background, projects

def main(argv=None,job=None):
    if argv is None and sys.argv[1:2] and sys.argv[1] in ('install','verify','uninstall'):
        from . import installer
        if sys.argv[1]=='install': return installer.install(sys.argv[2:],binary)
        if sys.argv[1]=='verify': return installer.verify(sys.argv[2:],binary)
        return installer.uninstall(sys.argv[2:])
    if argv is None and sys.argv[1:2]==['update']:
        return updates.manage(sys.argv[2:])
    if argv is None and sys.argv[1:2]==['rollback']:
        return updates.rollback(sys.argv[2:])
    if argv is None and sys.argv[1:2]==['manage']:
        from . import manager
        return manager.manage(sys.argv[2:],remember_workspace,last_workspace)
    if argv is None and sys.argv[1:2]==['config']:
        return settings.manage(sys.argv[2:])
    if argv is None and sys.argv[1:2]==['usage']:
        return meter.inspect(sys.argv[2:])
    if argv is None and sys.argv[1:2]==['projects']:
        return projects.manage(sys.argv[2:],remember_workspace,last_workspace)
    if argv is None and sys.argv[1:2] and sys.argv[1] in (*background.ACTIONS,'_worker'):
        resource.setrlimit(resource.RLIMIT_CORE,(0,0))
        return background.dispatch(sys.modules[__name__],sys.argv[1],sys.argv[2:])
    if sys.argv[1:2] in (['checkpoint'],['diff'],['export']):
        if os.getuid()==0 or os.geteuid()!=os.getuid(): fail('请用普通用户运行')
        os.umask(0o077)
        root=Path.home().resolve()/'PirtenCopies'
        if root.is_symlink() or not root.is_dir() or root.stat().st_uid!=os.getuid() or root.stat().st_mode&0o077:
            fail('副本根目录缺失或权限异常')
        state=Path.home()/'.local/share/pirten-native/last-workspace'
        if sys.argv[1] in ('diff','export'):
            from . import delivery
            return delivery.manage(sys.argv[1],sys.argv[2:],root,state,last_workspace)
        return checkpoint.manage(sys.argv[2:],root,state,last_workspace,verify_resume,snapshot)
    ap=argparse.ArgumentParser(prog='pirten-native',description='Linux 原生隔离，Codex 专用。仅编辑副本，不自动写回。')
    ap.epilog='本机安装 install，校验 verify，卸载 uninstall。签名更新 update，回滚 rollback。项目与配置界面 manage。配置校验与迁移 config。项目管理 projects list / name / use / forget。后台命令 start / status / attach / pause / resume / stop，详见 start --help。检查点 checkpoint，变更摘要 diff，本地补丁 export，用量 usage，子命令支持 --help'
    ap.add_argument('--version',action='version',version='Pirten Native '+VERSION)
    ap.add_argument('--mode',choices=['native'],default='native')
    ap.add_argument('--tool',choices=['codex'],default='codex')
    ap.add_argument('-w','--workspace',help='原始项目路径，配合 --resume 指定已有副本，省略则继续上次副本')
    ap.add_argument('workspace_path',nargs='?',help=argparse.SUPPRESS)
    ap.add_argument('--check',action='store_true',help='无需密钥，空目录自检')
    ap.add_argument('--prepare',action='store_true',help='只生成副本供审阅，不启动 Codex')
    ap.add_argument('--resume',action='store_true',help='直接编辑指定的已生成副本，不再过滤')
    ap.add_argument('--config',help='指定可信 TOML 文件，默认 ~/.config/pirten-native/network.toml')
    ap.add_argument('--init-config',action='store_true',help='创建默认配置，不覆盖已有文件')
    for cmd in ('check-network','show-config','doctor'):
        ap.add_argument('--'+cmd,action='store_true')
    keys=ap.add_mutually_exclusive_group()
    keys.add_argument('--save-key',action='store_true',help='隐藏输入并保存或替换桌面密钥环中的 Pirten 密钥')
    keys.add_argument('--forget-key',action='store_true',help='删除桌面密钥环中的 Pirten 密钥')
    keys.add_argument('--ask-key',action='store_true',help='此次仅手动输入，不读取或修改已保存密钥')
    ap.add_argument('--manual-review',action='store_true',help='本次改用人工审批')
    ap.add_argument('-c','--continue',dest='continuing',action='store_true',help='配合自动模式续跑，沿用目标、权限和剩余预算')
    ap.add_argument('--loop','--auto',dest='loop',action='store_true',help='自动开发并复核，完成后等待新目标')
    round_options=ap.add_mutually_exclusive_group()
    round_options.add_argument('-r','--max-rounds',type=int,help='每个里程碑的会话上限，含复核，范围 2–30')
    round_options.add_argument('-u','--unlimited-rounds','--infinite',dest='unlimited_rounds',action='store_true',help='不限制轮次数量，仍保留其他安全停止条件')
    ap.add_argument('-W','--workspace-write',action='store_true',help='自动模式保留 Codex 工作区限制和自动审核')
    ap.add_argument('-s','--subagents',nargs='?',type=int,const=2,choices=range(1,5),help='启用子 Agent，默认 2 个，允许 1–4 个')
    ap.add_argument('--plain',action='store_true',help='自动模式用滚动输出代替全屏界面')
    ap.add_argument('--no-messages',action='store_true',help='自动模式隐藏模型正文及结论')
    ap.add_argument('--no-notify',action='store_true',help='本次不发送桌面通知')
    ap.add_argument('--test-notify',action='store_true',help='单独验证桌面通知')
    meter.add_options(ap)
    quota.add_options(ap)
    reviewers.add_options(ap)
    projects.selector(ap)
    opts=ap.parse_args(argv)
    projects.select(ap,opts)
    if opts.workspace_path:
        if opts.workspace: ap.error('路径已通过 -w/--workspace 指定')
        opts.workspace=opts.workspace_path
    overrides=meter.overrides(opts)
    if opts.project is not None: opts.resume=True
    if opts.test_notify:
        if len(sys.argv)!=2: ap.error('--test-notify 需要单独使用')
        if not background.notify('test'): fail('桌面通知不可用')
        print('桌面通知已提交')
        return 0
    if opts.isolated_agents and not opts.loop:
        ap.error('--isolated-agents 仅用于自动模式')
    if opts.continuing:
        if not opts.loop: ap.error('--continue 需要 --loop')
        if opts.workspace: opts.resume=True
    if (opts.plain or opts.no_messages) and not opts.loop: ap.error('显示选项仅适用于 --loop')
    if opts.subagents and any((opts.prepare,opts.check,opts.check_network,opts.doctor,opts.init_config,opts.show_config,opts.save_key,opts.forget_key)):
        ap.error('--subagents 仅用于启动会话')
    if opts.workspace_write and not opts.loop: ap.error('--workspace-write 仅配合 --loop 使用')
    if opts.max_rounds is not None and (not opts.loop or not 2<=opts.max_rounds<=30):
        ap.error('--max-rounds 需配合 --loop，范围 2–30')
    if opts.unlimited_rounds and not opts.loop:
        ap.error('--unlimited-rounds 需配合 --loop')
    if opts.loop and any((opts.manual_review,opts.prepare,opts.check,opts.check_network,opts.doctor,
                          opts.init_config,opts.show_config,opts.save_key,opts.forget_key)):
        ap.error('--loop 不支持人工审批或管理操作')
    if sum([opts.check_network,opts.show_config,opts.doctor,opts.init_config,opts.check,opts.prepare,opts.resume])>1: ap.error('操作互斥')
    opts.check=opts.check or opts.check_network or opts.doctor
    if os.getuid()==0 or os.geteuid()!=os.getuid(): fail('请用普通用户运行')
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    manage=opts.save_key or opts.forget_key
    if (manage or opts.ask_key) and (opts.check or opts.show_config or opts.prepare or opts.init_config):
        ap.error('密钥操作不能与诊断或准备操作同时使用')
    if manage:
        if opts.resume or opts.config or opts.workspace is not None: ap.error('请单独执行密钥管理命令')
        if not all(f.isatty() for f in (sys.stdin,sys.stdout,sys.stderr)): fail('需要交互式终端')
        try:
            if opts.save_key: keyring('save',read_key())
            else: keyring('forget')
        except RuntimeError as e: fail(str(e))
        return 0
    allowed,p,r,limits=policy(opts,ap)
    derived=meter.derive_round_requests(opts,opts.budget,opts.unlimited_rounds)
    if derived is not None:
        overrides['max_requests']=derived
        print(f'按轮次自动设置累计 API 请求上限：{derived}',flush=True)
    try: meter.validate(opts.budget | overrides, allow_unlimited=True)
    except ValueError as e: ap.error(str(e))
    if opts.show_config: return 0
    if opts.doctor:
        tool=binary()
        home=Path.home().resolve()
        print('内核',platform.release(),'Python',platform.python_version(),'Codex',('~/'+str(tool.relative_to(home))) if tool.is_relative_to(home) else tool)
        subprocess.run([BW,'--version'],check=True)
    for sig in (signal.SIGTERM,signal.SIGHUP): signal.signal(sig,terminate)
    root=Path.home().resolve()/'PirtenCopies'
    if root.is_symlink(): fail('副本根目录不能是链接')
    root.mkdir(mode=0o700,exist_ok=True)
    if root.stat().st_uid!=os.getuid() or root.stat().st_mode&0o077: fail('副本根目录须归本人所有且权限为 700')
    state=Path.home()/'.local/share/pirten-native/last-workspace'
    if not opts.check:
        if opts.workspace is None and not opts.prepare:
            src=last_workspace(root,state)
            opts.resume=True
        else:
            src=Path(opts.workspace if opts.workspace is not None else './pirten-workspace').expanduser().absolute()
            if opts.resume and src.resolve()!=src: fail('续跑请指定副本真实路径，不使用链接或上级引用')
            src=src.resolve()
        if opts.resume:
            if src.parent!=root or not re.fullmatch('project-[a-z0-9_]{8}',src.name) or not src.is_dir() or src.is_mount():
                fail('继续模式只接受 ~/PirtenCopies/project-* 副本')
            verify_resume(src)
            work=src
        else:
            validate(src)
            if root.is_relative_to(src) or src.is_relative_to(root): fail('已有副本请使用 --resume')
    if not opts.prepare:
        tool=binary()
        if tool.is_relative_to(root) or (not opts.check and tool.is_relative_to(src)):
            fail('请使用项目外的可信 Codex')
        if not Path(BW).is_file(): fail('请安装 bubblewrap')
    with tempfile.TemporaryDirectory(prefix='pirten-',dir='/tmp') as temp:
        run=Path(temp)
        if opts.prepare:
            quota.check(root/'new',opts.disk)
            make_copy(src,root)
            return 0
        empty=run/'empty'
        empty.mkdir()
        uid,gid=os.getuid(),os.getgid()
        (run/'passwd').write_text(f'agent:x:{uid}:{gid}:agent:/home/agent:/bin/bash\n')
        (run/'group').write_text(f'agent:x:{gid}:agent\n')
        (run/'hosts').write_text('127.0.0.1 localhost pirten\n')
        (run/'nsswitch.conf').write_text('passwd: files\ngroup: files\nhosts: files\n')
        env={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8'}
        try: gate=Gateway(str(run/'api.sock'),'')
        except OSError as err: fail(f'无法创建本地 Unix 套接字，未启用共享网络：{err}')
        with gate as server, contextlib.ExitStack() as stack:
            web=None
            if allowed:
                web=stack.enter_context(Gateway(str(run/'web.sock'),'',allowed))
                web.diagnostic=opts.doctor or opts.check_network
                web.start()
            server.start()
            def launch(directory,mode,goal=None):
                args=command(tool,directory,run,'manual' if mode=='run' and opts.manual_review else mode)
                clean=env.copy()
                if mode in ('check','network'):
                    clean['PIRTEN_CANARY']='synthetic'
                    args.extend(os.readlink('/proc/self/ns/'+n) for n in ('net','pid','ipc','uts'))
                    args.extend([str(listener.getsockname()[1]),str(marker),str(other),str(credential)])
                    if mode=='network': args[args.index('--proc'):args.index('--proc')]=['--setenv','CHECK_HOSTS',' '.join(sorted(allowed))]
                if limits['enabled']:
                    clean['XDG_RUNTIME_DIR']='/run/user/'+str(uid)
                    args=['/usr/bin/systemd-run','--user','--scope','--quiet',
                          '-p','MemoryMax=%dM'%limits['memory_mib'],'-p','MemorySwapMax=%dM'%limits['swap_mib'],
                          '-p','CPUQuota=%d%%'%limits['cpu_percent'],'-p','TasksMax=%d'%limits['tasks'],'--']+args
                guard=None
                if mode in ('loop','run'):
                    ledger=meter.Ledger(state.parent,directory,opts.budget,overrides,mode=='run')
                    guard=runtime.Runtime(server,web,ledger,directory,opts.disk.copy(),verify_resume)
                if mode=='loop':
                    round_limit=None if opts.unlimited_rounds else (opts.max_rounds or 8)
                    return run_milestone(args,clean,goal,round_limit,directory,state,opts.workspace_write,
                                         opts.subagents or 0,opts.plain,opts.no_messages,opts.continuing,job,guard,opts.isolated_agents or 0)
                if mode=='run':
                    args.append(str(opts.subagents or 0))
                    guard.begin({})
                with runtime.process(guard,args,1,env=clean,cwd='/',close_fds=True) as child:
                    try:
                        if mode!='run': return child.wait(timeout=360)
                        # Record at startup, so closing an older session cannot replace a newer selection.
                        try: status=child.wait(timeout=3)
                        except subprocess.TimeoutExpired: status=None
                        if status in (None,0): remember_workspace(state,directory)
                        result=child.wait()
                        print(ledger.summary(),flush=True)
                        if guard.stop_code==30: return 30
                        if guard.stop_code or ledger.active.denied.is_set(): return 29
                        return result
                    except BaseException:
                        child.terminate()
                        try: child.wait(timeout=3)
                        except subprocess.TimeoutExpired: child.kill()
                        raise
            with tempfile.TemporaryDirectory(dir=Path.home(),prefix='.pirten-check-') as home,socket.socket() as listener:
                marker=Path(home)/'marker'
                credential=Path(home)/'.ssh/id_ed25519'
                credential.parent.mkdir()
                other=run/'other-project'
                for f in (marker,credential,other): f.write_text('synthetic')
                listener.bind(('127.0.0.1',0))
                listener.listen()
                network=opts.check_network or opts.doctor
                if network or not opts.check:
                    server.route=choose(p,r['pirten'],HOST)
                    if allowed: web.route=choose(p,r['web'],sorted(allowed)[0])
                if launch(empty,'network' if network else 'check'): fail('隔离或联网自检失败，已停止')
            if opts.check: return 0
            if not job and not all(f.isatty() for f in (sys.stdin,sys.stdout,sys.stderr)): fail('需要交互式终端')
            quota.check(root/'new',opts.disk)
            if not opts.resume: work=make_copy(src,root)
            else: print('继续编辑副本：',work,flush=True)
            import fcntl
            lock=stack.enter_context(open(state.parent/(work.name+'.lock'),'a'))
            try: fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError: fail('已有会话使用该副本，请先退出')
            journal=state.parent/(work.name+'.session.json')
            if opts.continuing:
                saved=session.load(journal,work)
                if opts.subagents is not None and opts.subagents!=saved['agents']: fail('续跑不能改变子 Agent 配置')
                if opts.workspace_write and not saved['restricted']: fail('原任务为完全权限，请新建受限任务')
                opts.workspace_write=saved['restricted']
                opts.subagents=saved['agents']
                if opts.isolated_agents and opts.isolated_agents!=saved.get('auditors',0):
                    fail('续跑不能改变独立审查设置')
                opts.isolated_agents=saved.get('auditors',0)
                saved_unlimited=saved.get('unlimited',False)
                requested_unlimited=opts.unlimited_rounds
                if opts.max_rounds is not None and saved_unlimited:
                    fail('无限轮次任务不能改为有限轮次，请继续使用 --unlimited-rounds')
                if opts.max_rounds is not None and not saved_unlimited and opts.max_rounds<=saved['used']:
                    fail('续跑预算不足，请显式增加 --max-rounds')
                opts.unlimited_rounds=saved_unlimited or requested_unlimited
                opts.max_rounds=None if opts.unlimited_rounds else (opts.max_rounds or saved['limit'])
                total_text='∞' if opts.unlimited_rounds else str(opts.max_rounds)
                print(f"恢复 {work.name} · 已用 {saved['used']}/{total_text} 轮 · 上次阶段为"+('复核' if saved['review'] else '开发'))
            if opts.isolated_agents: print(f'复核前串行运行 {opts.isolated_agents} 个独立只读 Agent，共用本轮 API 预算。')
            if opts.subagents: print(f'启用子 Agent · 并发目标 {opts.subagents} · 共用工作副本和权限，可能增加额度消耗。')
            if opts.loop:
                if not opts.no_messages: print('终端显示模型摘要，可能含项目内容。共享屏幕时使用 --no-messages。')
                if not opts.workspace_write:
                    print('注意：Codex 在 Bubblewrap 内完全权限，无逐次审批。可删除副本、占用磁盘、通过允许的网站传输数据。')
                print('自动模式按轮调用 API，可能消耗额度。每轮最长 60 分钟。Ctrl+C 停止。')
                print('目标将以 600 权限暂存于宿主，完成后删除。请勿输入任何凭据。')
                while True:
                    if opts.continuing:
                        goal=saved['goal']
                    else:
                        try:
                            if journal.exists() and input('存在未完成目标，可退出并用 --loop --continue 续跑。输入 NEW 改用新目标：')!='NEW': return 0
                            goal=input('请输入里程碑及验收条件（回车退出）：').strip()
                        except EOFError: return 0
                    if not goal: return 0
                    if len(goal)>2000 or not goal.isprintable(): fail('请输入不超过 2000 字的单行目标')
                    verify_resume(work)
                    if job:
                        try: server.key=keyring('lookup')
                        except RuntimeError: return 28
                        if not server.key or not re.fullmatch('[!-~]{1,512}',server.key): return 28
                    elif not server.key: server.key=session_key(opts.ask_key)
                    print('交接记录：',work/'HANDOFF.md',flush=True)
                    result=1
                    try: result=launch(work,'loop',goal)
                    except quota.DiskError as e:
                        print('磁盘保护：'+str(e),file=sys.stderr)
                        result=30
                    except KeyboardInterrupt:
                        result=130
                        raise
                    finally:
                        if not opts.no_notify: background.notify(result)
                    if job or result: return result
                    opts.continuing=False
                    print('本里程碑已通过 Codex 复核。等待新目标，当前不再调用 API。',flush=True)
            key=session_key(opts.ask_key)
            if opts.resume: verify_resume(work)
            server.key=key
            del key
            return launch(work,'run')

def entry():
    try:
        os.umask(0o077)
        with updates.lease(sys.argv[1:]):
            sys.exit(main())
    except lifecycle.MaintenanceError as e: fail(str(e))
    except ValueError: fail('数据或配置格式无效')
    except subprocess.TimeoutExpired: fail('检查超时')
    except KeyboardInterrupt: sys.exit(130)
    except meter.Denied: sys.exit(29)
    except quota.DiskError as e:
        print('磁盘保护：'+str(e),file=sys.stderr)
        sys.exit(30)
    except (EOFError,getpass.GetPassWarning): fail('无法安全获取终端输入')
    except OSError as e: fail('系统错误 '+str(e.errno))
