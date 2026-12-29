"""Local version transactions, restricted to the user's installed zipapp and policy."""
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile

from . import settings

MAX_APP=8*1024*1024
HASH=re.compile('[0-9a-f]{64}')
VERSION_PATTERN=re.compile(r'(?:0|[1-9]\d{0,5})(?:\.(?:0|[1-9]\d{0,5})){2}',re.ASCII)


class MaintenanceError(Exception):
    pass


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def version(text):
    if not isinstance(text,str) or not VERSION_PATTERN.fullmatch(text):
        raise MaintenanceError('版本格式无效')
    return tuple(map(int,text.split('.')))


def target():
    return Path.home()/'.local/bin/pirten-native'


def data():
    return Path.home()/'.local/share/pirten-native'


def store():
    return data()/'updates'


def safe(path,limit=8192):
    with os.fdopen(os.open(path,os.O_NOFOLLOW|os.O_NONBLOCK|os.O_RDONLY),'rb') as src:
        st=os.fstat(src.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or st.st_size>limit or st.st_uid!=os.getuid() or st.st_mode&0o022:
            raise MaintenanceError('版本文件权限、类型或大小异常')
        content=src.read(limit+1)
        if len(content)>limit: raise MaintenanceError('超过大小上限')
        return content


def record(path,default=None):
    try:
        obj=json.loads(safe(path))
        if not isinstance(obj,dict): raise ValueError
        return obj
    except FileNotFoundError:
        if default is None: raise
        return default
    except (ValueError,RecursionError): raise MaintenanceError('版本记录损坏') from None


def put(path,obj):
    settings.write(path,json.dumps(obj,sort_keys=True,separators=(',',':')).encode())


def check_bin():
    parent=target().parent
    if (parent.resolve()!=parent or not parent.is_dir() or parent.stat().st_uid!=os.getuid()
            or parent.stat().st_mode&0o002):
        raise MaintenanceError('安装目录异常，拒绝替换')
    if parent.stat().st_mode&0o020:
        # Ubuntu often uses a user-private group with 0775 for ~/.local/bin.
        import grp,pwd
        gid=parent.stat().st_gid
        user=pwd.getpwuid(os.getuid())
        if gid!=user.pw_gid or set(grp.getgrgid(gid).gr_mem)-{user.pw_name} or any(
                u.pw_gid==gid and u.pw_uid!=os.getuid() for u in pwd.getpwall()):
            raise MaintenanceError('安装目录允许其他用户写入')


@contextlib.contextmanager
def lock(exclusive):
    if os.getuid()==0 or os.getuid()!=os.geteuid(): raise MaintenanceError('请使用普通用户')
    settings.private(data())
    settings.private(store())
    fd=os.open(store(),os.O_RDONLY|os.O_NOFOLLOW|os.O_DIRECTORY)
    try:
        try: fcntl.flock(fd,(fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)|fcntl.LOCK_NB)
        except BlockingIOError: raise MaintenanceError('存在活动会话或维护任务，请稍后再试') from None
        yield fd
    finally: os.close(fd)


def health(app,config,expected=None):
    """Run only after establishing trust. Probe the staged pair with an empty HOME."""
    if not app.startswith(b'#!/usr/bin/python3 -I\n') or not 0<len(app)<=MAX_APP:
        raise MaintenanceError('入口格式无效')
    with tempfile.TemporaryDirectory(dir=store()) as tmp:
        root=Path(tmp)
        file=root/'candidate'
        settings.write(file,app,0o700)
        cfg=root/'.config/pirten-native/network.toml'
        cfg.parent.mkdir(mode=0o700,parents=True)
        settings.write(cfg,config)
        env={'HOME':tmp,'PATH':'/usr/bin:/bin','LANG':'C.UTF-8'}
        def run(*args,output=False):
            return subprocess.run([str(file),*args],cwd='/',env=env,timeout=12,check=True,
                                  stdin=subprocess.DEVNULL,stdout=subprocess.PIPE if output else subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL).stdout
        try:
            text=run('--version',output=True).decode('ascii').strip()
            if not text.startswith('Pirten Native '): raise ValueError
            found=text.split()[-1]
            version(found)
            if expected and found!=expected: raise ValueError
            run('--show-config')
            return found
        except (ValueError,OSError,subprocess.SubprocessError):
            raise MaintenanceError('候选版本自检失败，未替换入口') from None


def pair(app,cfg):
    return {'app':digest(app),'config':digest(cfg)}


def check_pair(item):
    if (not isinstance(item,dict) or set(item)!={'app','config'} or
        any(not isinstance(v,str) or not HASH.fullmatch(v) for v in item.values())):
        raise MaintenanceError('版本指纹不完整')
    return item


def archive(app,cfg):
    item=pair(app,cfg)
    folder=store()/'objects'
    settings.private(folder)
    for key,blob in [('app',app),('config',cfg)]:
        file=folder/item[key]
        if not os.path.lexists(file): settings.write(file,blob)
        if safe(file,MAX_APP)!=blob: raise MaintenanceError('备份内容校验失败')
    return item


def fetch(item):
    check_pair(item)
    folder=store()/'objects'
    settings.private(folder)
    app=safe(folder/item['app'],MAX_APP)
    cfg=safe(folder/item['config'],65536)
    if pair(app,cfg)!=item: raise MaintenanceError('回滚备份被修改，拒绝执行')
    return app,cfg


def finish():
    (store()/'pending.json').unlink()
    fd=os.open(store(),os.O_DIRECTORY|os.O_RDONLY)
    try: os.fsync(fd)
    finally: os.close(fd)


def recover():
    """Undo an interrupted pair exchange before starting another session. Caller holds both locks."""
    pending=store()/'pending.json'
    if not os.path.lexists(pending): return False
    check_bin()
    receipt=record(pending)
    before=check_pair(receipt.get('before'))
    after=check_pair(receipt.get('after'))
    previous=receipt.get('previous')
    if not isinstance(previous,dict): raise MaintenanceError('切换记录不完整')
    app,cfg=fetch(before)
    current=pair(safe(target(),MAX_APP),settings.read(settings.location()))
    for name in current:
        if current[name] not in (before[name],after[name]):
            raise MaintenanceError('中断后检测到外部改动，已保留两份文件')
    if current['config']!=before['config']: settings.write(settings.location(),cfg)
    if current['app']!=before['app']: settings.write(target(),app,0o700)
    put(store()/'installed.json',previous)
    finish()
    return True


def switch(app,cfg,expected,old,raw):
    """Caller holds an exclusive maintenance lease. Save a rollback pair before replacement."""
    check_bin()
    settings.parse(cfg)
    found=health(app,cfg,expected)
    with settings.lock():
        if safe(target(),MAX_APP)!=old or settings.read(settings.location())!=raw:
            raise MaintenanceError('安装文件已变更，请重新检查')
        if app==old and cfg==raw: return found
        before=archive(old,raw)
        if cfg!=raw: settings.backup(raw)
        after=pair(app,cfg)
        marker=store()/'installed.json'
        previous=record(marker,{})
        if previous and check_pair(previous.get('current'))['app']!=before['app']:
            raise MaintenanceError('已安装入口与版本记录不匹配')
        pending={'previous':previous,'before':before,'after':after}
        put(store()/'pending.json',pending)
        try:
            if cfg!=raw: settings.write(settings.location(),cfg)
            settings.write(target(),app,0o700)
            put(marker,dict(previous=before,current=after,version=found))
            if pair(safe(target(),MAX_APP),settings.read(settings.location()))!=after:
                raise MaintenanceError('新版本校验失败')
            finish()
        except BaseException:
            recover()
            raise
    return found


def rollback(restore_config):
    marker=record(store()/'installed.json',{})
    if not marker.get('previous'): raise MaintenanceError('没有可用的上一版本')
    app,cfg=fetch(marker['previous'])
    old=safe(target(),MAX_APP)
    _,raw=settings.load()
    current=check_pair(marker.get('current'))
    if digest(old)!=current['app']: raise MaintenanceError('入口已改动，无法回滚')
    if digest(raw)!=current['config'] and not restore_config:
        raise MaintenanceError('升级后配置已变更。确认同时恢复旧配置时加 --restore-config，当前配置仍会备份')
    return switch(app,cfg,None,old,raw)
