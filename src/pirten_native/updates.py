"""Opt-in signed updates from a private, host-only inbox. Never discover signing keys."""
import argparse
import contextlib
import fcntl
import json
import os
from pathlib import Path
import sys

from . import lifecycle as lc, settings, VERSION

PREFIX=b'pirten-native:linux-x86_64:zipapp:v1\n'


def trust():
    info=lc.record(lc.store()/'trust.json',{})
    if not info: return {'key':'','auto':False}
    if (set(info)!={'key','auto'} or not isinstance(info['key'],str)
            or not lc.HASH.fullmatch(info['key']) or type(info['auto']) is not bool):
        raise lc.MaintenanceError('信任设置损坏，请重新核对发布公钥')
    return info


def inbox():
    path=lc.store()/'inbox'
    settings.private(path)
    return path


def manifest(app,version):
    lc.version(version)
    obj=dict(format=1,product='pirten-native',arch='linux-x86_64',
             version=version,sha256=lc.digest(app),bytes=len(app))
    return (json.dumps(obj,sort_keys=True,separators=(',',':'))+'\n').encode('ascii')


def candidate(key):
    if not key: raise lc.MaintenanceError('尚未指定可信发布公钥，已拒绝更新')
    folder=inbox()
    if not os.path.lexists(folder/'release.json'): return None
    raw=lc.safe(folder/'release.json',2048)
    sig=lc.safe(folder/'release.sig',64)
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        from cryptography.exceptions import InvalidSignature
    except ImportError: raise lc.MaintenanceError('验签需要系统 python3-cryptography') from None
    try:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(key)).verify(sig,PREFIX+raw)
        v=json.loads(raw)['version']
        newer=lc.version(v)>lc.version(VERSION)
        app=lc.safe(folder/'pirten-native',lc.MAX_APP)
        if raw!=manifest(app,v): raise ValueError
    except (InvalidSignature,KeyError,ValueError,TypeError,RecursionError):
        raise lc.MaintenanceError('更新签名、目标平台、清单或内容校验失败，拒绝执行') from None
    if not newer: return None
    return v,app


def apply(item):
    v,app=item
    old=lc.safe(lc.target(),lc.MAX_APP)
    _,raw=settings.load()
    actual=lc.switch(app,settings.migrate(raw),v,old,raw)
    print('已更新 Pirten Native',actual,'· 可用 pirten-native rollback 恢复',flush=True)


def manage(argv):
    parser=argparse.ArgumentParser(prog='pirten-native update',description='只接受私有 inbox 内由指定发布公钥签名的新版入口。默认关闭。')
    sub=parser.add_subparsers(dest='action',required=True)
    sub.add_parser('status',help='显示当前版本、公钥指纹和本地收件箱')
    sub.add_parser('trust',help='首次固定 Ed25519 发布公钥，须从独立可信渠道核实').add_argument('public_key',help='32 字节原始公钥，64 位小写十六进制')
    sub.add_parser('untrust',help='关闭自动更新并取消已固定的公钥')
    sub.add_parser('auto',help='在启动新会话时检查本地签名包').add_argument('mode',choices=['on','off'])
    sub.add_parser('check',help='只验签、校验入口内容和版本号，不执行候选版本')
    sub.add_parser('apply',help='验证新版本，通过离线自检后切换')
    opts=parser.parse_args(argv)
    info=trust() if opts.action!='untrust' else {}
    path=lc.store()/'trust.json'
    if opts.action=='status':
        print('当前版本',VERSION,'· 自动更新',('开' if info['auto'] else '关'))
        print('Ed25519 公钥 SHA-256',lc.digest(bytes.fromhex(info['key'])) if info['key'] else '未配置')
        print('本地收件箱',inbox())
        return
    if opts.action=='trust':
        if not lc.HASH.fullmatch(opts.public_key) or not any(bytes.fromhex(opts.public_key)):
            parser.error('需要 64 位小写十六进制 Ed25519 公钥')
        if info['key'] and info['key']!=opts.public_key:
            parser.error('已有不同公钥，须先明确执行 update untrust')
        info['key']=opts.public_key
        lc.put(path,info)
        print('已固定公钥，SHA-256',lc.digest(bytes.fromhex(info['key'])))
    elif opts.action=='untrust':
        lc.put(path,{})
        print('已取消公钥及自动更新')
    elif opts.action=='auto':
        if not info['key']: parser.error('需先使用 update trust 固定可信公钥')
        info['auto']=opts.mode=='on'
        lc.put(path,info)
        print('本地自动更新',opts.mode)
    else:
        item=candidate(info['key'])
        if not item: print('没有更高版本')
        elif opts.action=='check': print('签名与内容校验通过，可升级至',item[0])
        else: apply(item)


def rollback(argv):
    parser=argparse.ArgumentParser(prog='pirten-native rollback',description='从本机核对过的备份恢复上一版入口和配套配置。')
    parser.add_argument('--restore-config',action='store_true',help='确认恢复旧设置，另备份升级后修改过的配置')
    opts=parser.parse_args(argv)
    info=trust()
    if info['auto']: lc.put(lc.store()/'trust.json',info|{'auto':False})
    v=lc.rollback(opts.restore_config)
    print('已恢复 Pirten Native',v,'及配套配置，自动更新已关闭')


@contextlib.contextmanager
def lease(argv):
    installed=Path(sys.argv[0]).absolute()==lc.target()
    cmd=argv[0] if argv else ''
    manual=cmd in ('update','rollback','uninstall')
    if not installed:
        if manual and '--help' not in argv and '-h' not in argv:
            raise lc.MaintenanceError('请使用已安装的 ~/.local/bin/pirten-native 入口管理版本')
        yield
        return
    pending=lc.store()/'pending.json'
    read_only=(cmd=='update' and argv[1:2] in (['check'],['status']))
    exclusive=(manual and not read_only) or os.path.lexists(pending)
    with lc.lock(exclusive) as fd:
        if os.path.lexists(pending):
            if not exclusive: raise lc.MaintenanceError('存在未完成的切换，请重试')
            with settings.lock(): lc.recover()
            print('已恢复上次中断前的版本，请重新启动',file=sys.stderr)
            raise SystemExit(1)
        diagnostics={'--version','--help','-h','--check','--doctor','--check-network','--show-config',
                     '--prepare','--init-config','--test-notify','--save-key','--forget-key'}
        if not diagnostics.intersection(argv) and cmd in ('','start','--loop','--workspace','--project','--resume') and trust()['auto']:
            try: fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:
                try: fcntl.flock(fd,fcntl.LOCK_SH|fcntl.LOCK_NB)
                except BlockingIOError: raise lc.MaintenanceError('版本维护中，请稍后重试') from None
                print('已有活动会话，暂缓本地自动更新',file=sys.stderr)
            else:
                info=trust()
                if info['auto']:
                    item=candidate(info['key'])
                    if item:
                        apply(item)
                        # Descriptor is close-on-exec. Never keep running with mixed modules.
                        os.execv(lc.target(),[str(lc.target()),*argv])
                fcntl.flock(fd,fcntl.LOCK_SH)
        yield
