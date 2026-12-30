"""Host accounting. No request text, response text or authentication material is stored."""
import argparse
from contextlib import contextmanager
import json
import os
import re
import secrets
import stat
import threading
import socket
import weakref
import time

from . import projects, session

DEFAULTS = dict(requests_per_round=90, max_requests=720, max_tokens=0,
                max_cost_cents=0, input_cents_per_million=0, output_cents_per_million=0)
COUNTERS = ('requests','round_requests','round','input','output','reports','http','ws')
TEMPLATE = """
[budget]
# 真实上游 HTTP 请求（含重试）和客户端 WebSocket 数据消息。按轮和里程碑硬限制。
requests_per_round = 90
max_requests = 720
# 下面是根据服务端 usage 判断的停止阈值，0 关闭。并行、在途请求和缺失用量会造成误差。
max_tokens = 0
# 金额单位为同一币种的分。估算总价需要自行填写每百万输入与输出 Token 的单价。
max_cost_cents = 0
input_cents_per_million = 0
output_cents_per_million = 0
"""


def validate(values, allow_unlimited=False):
    if not isinstance(values,dict) or set(values)-set(DEFAULTS):
        raise ValueError('预算字段无效')
    limits = DEFAULTS | values
    if any(type(n) is not int or not 0 <= n <= 10**12 for n in limits.values()):
        raise ValueError('预算必须是非负整数')
    minimum = 0 if allow_unlimited else 1
    if not 1 <= limits['requests_per_round'] <= 1000000 or not minimum <= limits['max_requests'] <= 1000000:
        raise ValueError('每轮请求上限范围为 1–1000000，累计请求上限须为 1–1000000')
    if limits['max_cost_cents'] and not (limits['input_cents_per_million'] and limits['output_cents_per_million']):
        raise ValueError('启用金额估算前须填写输入和输出单价')
    return limits


def add_options(parser):
    parser.add_argument('--max-requests',type=parse_max_requests,
                        help='本次里程碑的累计 API 请求上限，含重试与子任务，可写 unlimited')
    parser.add_argument('--requests-per-round',type=int,help='每轮 API 请求上限')
    parser.add_argument('--max-cost-cents',type=int,help='本次估算金额停止阈值（分），须配置输入输出单价')
    parser.add_argument('--max-tokens',type=int,help='报告用量达到此数后停止新请求')


def overrides(opts):
    result = {}
    for key in ('max_requests','requests_per_round','max_tokens','max_cost_cents'):
        n = getattr(opts,key,None)
        if n is not None:
            if key == 'max_requests' and n == 'unlimited':
                result[key]=0
                continue
            if n <= 0: raise SystemExit('命令行预算须为正整数，累计请求上限请用 unlimited 表示无限')
            result[key]=n
    try: validate({k:v for k,v in result.items() if k!='max_cost_cents'}, allow_unlimited=True)
    except ValueError as e: raise SystemExit(str(e)) from None
    return result


def parse_max_requests(value):
    if value.casefold() in ('unlimited','infinite'):
        return 'unlimited'
    try:
        number=int(value)
    except ValueError:
        raise argparse.ArgumentTypeError('累计请求上限须为正整数或 unlimited') from None
    if number <= 0:
        raise argparse.ArgumentTypeError('累计请求上限须为正整数或 unlimited')
    return number


def derive_round_requests(opts, budget, unlimited=False):
    """Derive a finite cumulative request cap from round settings."""
    if unlimited or getattr(opts, 'max_rounds', None) is None:
        return None
    if getattr(opts, 'max_requests', None) is not None:
        return None
    per_round = getattr(opts, 'requests_per_round', None) or budget['requests_per_round']
    total = opts.max_rounds * per_round
    if total < 1 or total > 1000000:
        raise SystemExit('按轮数计算的累计请求上限须在 1–1000000 范围内')
    return total


def private_record(path):
    try:
        with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),'rb') as file:
            info=os.fstat(file.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_nlink!=1 or info.st_mode&0o077 or info.st_size>131072:
                raise ValueError
            return json.loads(file.read(131073))
    except FileNotFoundError: raise
    except (OSError,ValueError,RecursionError):
        raise SystemExit('用量文件损坏或权限异常，已停止') from None


def read(path):
    data=private_record(path)
    try:
        if (not isinstance(data,dict) or data['version']!=1 or
            not re.fullmatch('[0-9a-f]{32}',data['id']) or
            any(type(data[k]) is not int or data[k]<0 for k in COUNTERS) or
            data['requests']!=data['http']+data['ws'] or data['round_requests']>data['requests'] or
            validate(data['limits'], allow_unlimited=True)!=data['limits']):
            raise ValueError
        traffic=data.setdefault('traffic',{})
        if not isinstance(traffic,dict) or len(traffic)>301:
            raise ValueError
        for name,row in traffic.items():
            if (not re.fullmatch('[a-z0-9.-]{1,253}',name) or not isinstance(row,list)
                or len(row)!=2 or any(type(n) is not int or not 0<=n<2**64 for n in row)):
                raise ValueError
        return data
    except (KeyError,ValueError,TypeError):
        raise SystemExit('用量文件无效，已停止') from None


def microcents(data):
    limits=data['limits']
    return data['input']*limits['input_cents_per_million'] + data['output']*limits['output_cents_per_million']


def summary(data):
    limits=data['limits']
    total='∞' if limits['max_requests']==0 else str(limits['max_requests'])
    text=(f"API {data['requests']}/{total} · 本轮 {data['round_requests']}/{limits['requests_per_round']}"
          f" · HTTP {data['http']} · WS {data['ws']} · 用量报告 {data['reports']}")
    if data['reports']:
        text+=f" · 输入 {data['input']} 输出 {data['output']}"
        if limits['input_cents_per_million'] and limits['output_cents_per_million']:
            text+=f" · 估算 {microcents(data)/1000000:.3f} 分"
    rows=data.get('traffic',{}).values()
    up,down=(sum(row[i] for row in rows) for i in (0,1))
    return text+f' · ↑ {up/1024:.1f} KiB ↓ {down/1024:.1f} KiB'


def inspect(argv):
    parser=argparse.ArgumentParser(prog='pirten-native usage',description='最近一次里程碑及交互会话用量')
    from pathlib import Path
    parser.add_argument('--workspace',type=Path)
    parser.add_argument('--domains',action='store_true',help='列出已连接域名及双向字节数，不含网址或正文')
    projects.selector(parser)
    opts=parser.parse_args(argv)
    projects.select(parser,opts)
    root,base=projects.locations()
    from .cli import last_workspace
    work=opts.workspace.expanduser().absolute() if opts.workspace else last_workspace(root,base/'last-workspace')
    if work.parent!=root or not projects.ID.fullmatch(work.name) or work.is_symlink():
        parser.error('副本路径无效')
    for mode,title in (('loop','自动'),('interactive','交互')):
        try: data=read(base/f'{work.name}.{mode}.usage.json')
        except FileNotFoundError:
            print(work.name,title,'尚无记录')
            continue
        print(work.name,title,summary(data))
        if opts.domains:
            for name,(up,down) in sorted(data['traffic'].items()):
                print(f'  {name} · 发出 {up} B · 收到 {down} B')
    print('请求按上游尝试计数。Token 和估价依赖服务端报告，不代表实际账单。')


class Denied(Exception):
    """Refuse to forward further requests for this specific round."""


class Ledger:
    def __init__(self,base,work,settings,overrides=None,interactive=False):
        self._lock=threading.RLock()
        self.path=base/(work.name+('.interactive' if interactive else '.loop')+'.usage.json')
        self.settings=validate(settings, allow_unlimited=True)
        self.overrides=overrides or {}
        self.active=None
        self.data=None
        self.failure=threading.Event()

    def begin(self,progress):
        # Bind the journal to a single private ledger. Never reset an existing
        # milestone merely because its previous process is gone.
        with self._lock:
            if 'ledger' in progress:
                try: data=read(self.path)
                except FileNotFoundError: raise SystemExit('续跑用量记录丢失，拒绝重置预算') from None
                if data['id']!=progress['ledger']:
                    raise SystemExit('续跑记录与预算不匹配')
                limits=data['limits'].copy()
                for key in ('max_requests','requests_per_round','max_tokens','max_cost_cents'):
                    if self.settings[key] and (not limits[key] or self.settings[key]<limits[key]):
                        limits[key]=self.settings[key]
                if limits['max_cost_cents'] and not data['limits']['max_cost_cents']:
                    for k in ('input_cents_per_million','output_cents_per_million'):
                        limits[k]=self.settings[k]
            else:
                data=dict.fromkeys(COUNTERS,0)
                data.update(id=secrets.token_hex(16),version=1,traffic={})
                limits=self.settings
            try: data['limits']=validate(limits|self.overrides, allow_unlimited=True)
            except ValueError as e: raise SystemExit(str(e)) from None
            self.data=data
            self._save()
            progress['ledger']=data['id']

    def _save(self):
        try:
            session.write(self.path,self.data)
        except OSError:
            self.failure.set()
            raise Denied('无法保存预算记录') from None

    def summary(self):
        with self._lock: return summary(self.data)

    def reached(self):
        d=self.data
        cap=d['limits']
        return ((cap['max_requests'] and d['requests']>=cap['max_requests']) or
                (cap['max_tokens'] and d['input']+d['output']>=cap['max_tokens']) or
                (cap['max_cost_cents'] and microcents(d)>=cap['max_cost_cents']*1000000))

    @contextmanager
    def round(self,number,api,web=None):
        with self._lock:
            if self.active is not None or self.failure.is_set(): raise Denied
            # Separate reviewer processes and the main verifier share one round.
            if self.data['round']!=number:
                self.data.update(round=number,round_requests=0)
            self._save()
            self.active=permit=Permit(self)
            api.permit=permit
            if web: web.permit=permit
        try:
            yield permit
        finally:
            with self._lock:
                self.active=None
                permit.revoke()
                api.permit=None
                if web: web.permit=None
                self._save()


class Permit:
    def __init__(self,ledger):
        self.ledger=ledger
        self.denied=threading.Event()
        self.flushed=time.monotonic()
        self.channels=weakref.WeakSet()

    def track(self,stream):
        with self.ledger._lock:
            if self.ledger.active is not self or self.denied.is_set(): raise Denied
            # urllib3 SSLTransport wraps another SSLSocket for HTTPS proxies.
            self.channels.add(getattr(stream,'socket',stream))

    def revoke(self):
        # Called with the accounting lock held, before the next profile may use the gateway.
        for stream in list(self.channels):
            try: stream.shutdown(socket.SHUT_RDWR)
            except OSError: pass
        self.channels.clear()

    def transfer(self,name,up,size):
        # API message bodies and verified CONNECT payloads only. No headers or URLs.
        ledger=self.ledger
        with ledger._lock:
            if ledger.active is not self or ledger.failure.is_set(): raise Denied
            traffic=ledger.data['traffic']
            if name not in traffic and len(traffic)>=301:
                self.denied.set()
                raise Denied
            row=traffic.setdefault(name,[0,0])
            row[0 if up else 1]+=size
            if time.monotonic()-self.flushed>=2:
                ledger._save()
                self.flushed=time.monotonic()


    def reserve(self,kind):
        ledger=self.ledger
        with ledger._lock:
            if ledger.active is not self: raise Denied
            d=ledger.data
            if ledger.failure.is_set() or ledger.reached() or d['round_requests']>=d['limits']['requests_per_round']:
                self.denied.set()
                raise Denied
            d['requests']+=1
            d['round_requests']+=1
            d[kind]+=1
            ledger._save()

    def report(self,raw):
        # Only upstream usage is authoritative here. Never trust agent stdout.
        try:
            event=json.loads(raw)
            if event.get('type') not in (None,'response.completed','response.failed','response.incomplete'):
                return
            usage=event.get('response',event).get('usage')
            a,b=usage['input_tokens'],usage['output_tokens']
            if any(type(n) is not int or not 0<=n<=10**12 for n in (a,b)): return
        except (AttributeError,KeyError,ValueError,TypeError,RecursionError):
            return
        ledger=self.ledger
        with ledger._lock:
            if ledger.active is not self: return
            ledger.data['input']+=a
            ledger.data['output']+=b
            ledger.data['reports']+=1
            ledger._save()


class Reports:
    """Read bounded response events incrementally without retaining a transcript."""
    MAX=2*1024*1024
    def __init__(self,permit,sse=False):
        self.permit=permit
        self.sse=sse
        self.buf=bytearray()
        self.drop=False

    def push(self,chunk,final=False):
        if self.sse:
            lines=chunk.split(b'\n')
            for i,line in enumerate(lines):
                self.add(line)
                if i<len(lines)-1 or final: self.finish()
        else:
            self.add(chunk)
            if final: self.finish()

    def add(self,chunk):
        if len(self.buf)+len(chunk)>self.MAX: self.drop=True
        if not self.drop: self.buf.extend(chunk)

    def finish(self):
        if self.buf and not self.drop:
            if not self.sse:
                self.permit.report(self.buf)
            elif self.buf.startswith(b'data:'):
                self.permit.report(self.buf[5:])
        self.buf.clear()
        self.drop=False
