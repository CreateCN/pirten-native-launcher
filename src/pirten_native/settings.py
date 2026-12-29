"""Validated, versioned network policy with atomic edits and private backups."""
import argparse
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import tomllib

from . import meter, quota

HOST='api.pirten.com'
SCHEMA=1
SETS={
 'github':'github.com api.github.com raw.githubusercontent.com codeload.github.com objects.githubusercontent.com release-assets.githubusercontent.com',
 'go':'proxy.golang.org sum.golang.org storage.googleapis.com',
 'npm':'registry.npmjs.org',
 'pypi':'pypi.org files.pythonhosted.org',
}
SETS['rust']='index.crates.io static.crates.io crates.io'
TEMPLATE="""# 配置格式版本。旧文件可用 pirten-native config migrate 迁移。
schema_version = 1
# 组和精确域名取并集。均为空时仅保留 API。改后重启生效。
# 可选 github、go、npm、pypi、rust。go 包含共享存储 storage.googleapis.com。
groups = ["github", "go", "npm", "pypi", "rust"]
# 仅 HTTPS 443，不接受通配符、IP、URL。每次重定向的新连接重新检查。
domains = ["go.dev", "pkg.go.dev", "docs.github.com", "docs.python.org", "developer.mozilla.org", "stackoverflow.com"]

[proxy]
# auto 检测本地代理，proxy 强制指定 url，direct 仅用本地公网 IPv4 解析。
mode = "auto"
# 非空时只验证这一个上游。留空时检查代理环境、GNOME 手动设置和本机 7890。
# 支持 http、https、socks5h，限 127.0.0.1 或 localhost，必须有端口，不接受凭据。
url = "http://127.0.0.1:7890"
# true 交由可信代理解析（Fake-IP 必须开启）。false 本地校验公网地址后向代理提交 IP。
remote_dns = true
# 仅 auto 在启动探测失败时可显式允许直连。运行中断线不切换。
fallback_direct = false

[routing]
# auto 继承 proxy.mode，proxy 强制代理且禁止直连回退，direct 仅直连。
pirten = "auto"
web = "proxy"

[resources]
# 为每次 bwrap 单独建立 systemd 用户 scope。启用后失败即停止。
enabled = true
# 内存与交换空间上限，单位 MiB，交换空间可为 0。
memory_mib = 8192
swap_mib = 1024
# CPU 百分比（100 为一个逻辑核心）及最大任务数（含线程）。
cpu_percent = 400
tasks = 1024
"""+meter.TEMPLATE+quota.TEMPLATE
def endpoint(url):
    m=re.fullmatch(r'(http|https|socks5h?)://(127\.0\.0\.1|localhost):([0-9]{1,5})/?',url)
    if not m or not 0<int(m[3])<65536: raise ValueError()
    return m[1],m[2],int(m[3])

def domain(value):
    if not value.isascii(): raise ValueError('域名请使用 ASCII 或已编码的域名')
    name=value.lower()
    if (len(name)>253 or not re.fullmatch(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}',name)
        or name.endswith(('.local','.localhost','.internal','.home.arpa','.onion','.lan','.ts.net','.invalid','.test','.example','.arpa'))):
        raise ValueError('仅支持精确公网域名，不含协议、通配符、端口或路径')
    return name


DEFAULTS={
    'proxy':dict(mode='direct',url='',remote_dns=True,fallback_direct=False),
    'routing':dict(pirten='auto',web='auto'),
    'resources':dict(enabled=False,memory_mib=8192,swap_mib=1024,cpu_percent=400,tasks=1024),
    'budget':meter.DEFAULTS,
    'disk':quota.DEFAULTS,
}
FIELDS=['groups','domains']+[group+'.'+key for group,items in DEFAULTS.items() for key in items]
BACKUP=re.compile(r'network-[a-f0-9]{64}\.toml')


def allowed(data):
    hosts={domain(item) for item in data['domains']}
    for group in data['groups']:
        if group not in SETS: raise ValueError('预设组不存在')
        hosts.update(SETS[group].split())
    if HOST in hosts or len(hosts)>300: raise ValueError('白名单须排除 API 域名且最多 300 项')
    return hosts


def normalize(cfg):
    """Defaults for absent legacy keys must match the original launcher."""
    if not isinstance(cfg,dict) or set(cfg)-{'schema_version','groups','domains',*DEFAULTS}:
        raise ValueError('配置存在未知字段')
    if type(cfg.get('schema_version',0)) is not int or cfg.get('schema_version',0) not in (0,SCHEMA):
        raise ValueError('不支持此配置版本')
    out={'schema_version':SCHEMA}
    for key in ('groups','domains'):
        items=cfg.get(key,[])
        if type(items)!=list or any(type(v)!=str for v in items):
            raise ValueError('站点组和域名须为字符串列表')
        out[key]=list(dict.fromkeys(items))
    allowed(out)
    for group,defaults in DEFAULTS.items():
        entry=cfg.get(group,{})
        if not isinstance(entry,dict) or any(k not in defaults or type(v)!=type(defaults[k]) for k,v in entry.items()):
            raise ValueError('配置字段或类型错误')
        out[group]=defaults|entry
    out['budget']=meter.validate(out['budget'])
    try: out['disk']=quota.validate(out['disk'])
    except ValueError: raise ValueError('工作卷可设为 0 或 64–8192 MiB，空间警戒值至少 64 MiB') from None
    p=out['proxy']
    if p['url']:
        try: endpoint(p['url'])
        except ValueError: raise ValueError('上游仅限本机 HTTP、HTTPS、SOCKS5、SOCKS5H 地址和端口，不可含认证') from None
    if any(v not in ('direct','auto','proxy') for v in [p['mode'],*out['routing'].values()]):
        raise ValueError('模式须为 direct、auto 或 proxy')
    if p['mode']=='proxy' and not p['url']: raise ValueError('强制代理需要上游 URL')
    if any(not (0 if k=='swap_mib' else 1)<=v<=1048576 for k,v in out['resources'].items() if k!='enabled'):
        raise ValueError('资源限制超出范围')
    return out


def parse(raw):
    if len(raw)>65536: raise ValueError('配置超过 64 KiB')
    try:
        data=tomllib.loads(raw.decode('utf-8'))
    except (RecursionError,ValueError,OverflowError):
        raise ValueError('TOML 格式错误') from None
    return normalize(data),data.get('schema_version',0)


def value(cfg,key):
    if '.' not in key: return cfg[key]
    a,b=key.split('.')
    return cfg[a][b]


def render(cfg):
    cfg=normalize(cfg)
    lines=[]
    section=''
    for line in TEMPLATE.splitlines():
        if line.startswith('['): section=line[1:-1]+'.'
        if line and not line.startswith(('#','[')):
            key=line.split(' = ',1)[0]
            line=key+' = '+json.dumps(value(cfg,section+key),ensure_ascii=False)
        lines.append(line)
    raw=('\n'.join(lines)+'\n').encode()
    if parse(raw)[0]!=cfg: raise ValueError('配置保存校验失败')
    return raw


def changed(cfg,key,text):
    """Only parse the expected scalar type. No generic TOML or command evaluation."""
    if key not in FIELDS: raise ValueError('未知配置项')
    old=value(cfg,key)
    text=text.strip()
    if isinstance(old,list):
        item=[t for t in re.split(r'[\s,，]+',text) if t]
    elif isinstance(old,bool):
        if text not in ('true','false'): raise ValueError('请输入 true 或 false')
        item=text=='true'
    elif isinstance(old,int):
        if not re.fullmatch('[0-9]{1,13}',text): raise ValueError('请输入非负整数')
        item=int(text)
    else: item=text
    if '.' in key:
        a,b=key.split('.')
        return normalize(cfg|{a:cfg[a]|{b:item}})
    return normalize(cfg|{key:item})


def location():
    return Path.home()/'.config/pirten-native/network.toml'


def private(directory):
    if directory.is_symlink() or directory.resolve()!=directory.absolute():
        raise ValueError('配置目录不能是链接')
    directory.mkdir(mode=0o700,parents=True,exist_ok=True)
    st=directory.stat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid!=os.getuid() or st.st_mode&0o077:
        raise ValueError('配置目录应为当前用户专有目录，权限 700')


def read(path):
    if path.resolve().is_relative_to(Path.home().resolve()/'PirtenCopies'):
        raise ValueError('禁止从工作副本加载配置')
    with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),'rb') as f:
        st=os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_size>65536 or st.st_uid not in (0,os.getuid()) or st.st_mode&0o022 or st.st_nlink!=1:
            raise ValueError('配置必须是本人或 root 持有、无其他写入权的单链接普通文件')
        return f.read(65537)


def load(path=None):
    raw=read(path or location())
    return parse(raw)[0],raw


@contextlib.contextmanager
def lock():
    parent=location().parent
    private(parent)
    # Lock the directory itself, so a stale or linked lock file cannot be used.
    fd=os.open(parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX)
        yield
    finally: os.close(fd)


def write(path,raw,mode=0o600):
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as out:
        name=Path(out.name)
        try:
            out.write(raw)
            os.fchmod(out.fileno(),mode)
            out.flush()
            os.fsync(out.fileno())
            name.replace(path)
            fd=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
            try: os.fsync(fd)
            finally: os.close(fd)
        finally: name.unlink(missing_ok=True)


def initialize():
    with lock():
        if os.path.lexists(location()): raise ValueError('已有配置，未覆盖')
        write(location(),render(parse(TEMPLATE.encode())[0]))


def backup_dir():
    return location().parent/'backups'


def backup(raw):
    # Call with the configuration directory locked.
    parse(raw)
    private(backup_dir())
    file=backup_dir()/('network-'+hashlib.sha256(raw).hexdigest()+'.toml')
    if os.path.lexists(file):
        if read(file)!=raw: raise ValueError('旧备份校验失败')
    else: write(file,raw)
    return file.name


def save(before,after):
    parse(before)
    parse(after)
    with lock():
        if read(location())!=before: raise ValueError('配置已被其他进程修改，请重新加载')
        if before==after: return None
        name=backup(before)
        write(location(),after)
        return name


def restore(name):
    if not BACKUP.fullmatch(name): raise ValueError('需要完整的备份文件名')
    private(backup_dir())
    _,raw=load(backup_dir()/name)
    if hashlib.sha256(raw).hexdigest()!=name[8:-5]: raise ValueError('备份内容已更改')
    return raw


def migrate(raw):
    data,version=parse(raw)
    return raw if version==SCHEMA else render(data)


def manage(argv):
    if os.getuid()==0 or os.getuid()!=os.geteuid(): raise SystemExit("请用普通用户运行")
    parser=argparse.ArgumentParser(prog='pirten-native config',description='管理默认配置，保存前自动备份，变更仅对新进程生效。')
    sub=parser.add_subparsers(dest='action',required=True)
    sub.add_parser('validate',help='离线检查语法、权限及可用字段')
    sub.add_parser('migrate',help='迁移旧配置，保留有效设置，注释按模板重建')
    sub.add_parser('backups',help='列出已保存的配置备份')
    sub.add_parser('restore',help='恢复指定备份，先保存当前配置').add_argument('name')
    change=sub.add_parser('set',help='更改单项，组和域名以逗号分隔，中文注释按模板重建')
    change.add_argument('field',choices=FIELDS)
    change.add_argument('value',help='无凭据的本机 URL、数字、true/false、模式或列表')
    opts=parser.parse_args(argv)
    try:
        if opts.action=='backups':
            if backup_dir().exists():
                private(backup_dir())
                for p in sorted(backup_dir().iterdir()):
                    if BACKUP.fullmatch(p.name): print(p.name)
            return
        cfg,raw=load()
        if opts.action=='validate':
            print(f'配置有效 · 格式 {parse(raw)[1]} · {len(allowed(cfg))} 个 HTTPS 域名')
            return
        if opts.action=='migrate': new=migrate(raw)
        elif opts.action=='restore': new=restore(opts.name)
        else:
            data=changed(cfg,opts.field,opts.value)
            new=render(data) if data!=cfg else raw
        backup=save(raw,new)
        print('已保存，备份为 '+backup if backup else '无需更改')
    except (OSError,ValueError) as e:
        parser.error(str(e) if isinstance(e,ValueError) else '无法安全访问配置')
