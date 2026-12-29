"""Optional bounded workspace. Only a trusted bootstrap may hand the host a tmpfs FD."""
import contextlib
import ctypes
import hashlib
import os
from pathlib import Path
import shutil
import socket
import stat
import subprocess
import tempfile

MIB=1024*1024
DEFAULTS=dict(workspace_mib=0,min_free_mib=2048)
TEMPLATE="""
[disk]
# 0 使用原有工作副本直写。64–8192 改用受限 tmpfs，每轮结束核对后保存到副本。
# 额度包含现有文件，会占用内存，强制断电等故障可能丢失尚未保存的本轮工作。
workspace_mib = 0
# 宿主磁盘可用空间警戒值，单位 MiB。低于此值停止新轮次和正在运行的任务。
min_free_mib = 2048
"""
BOOTSTRAP="""import os,socket
with socket.socket(fileno=%d) as bootstrap:
    handle=os.open('/workspace',os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    socket.send_fds(bootstrap,[b'Q'],[handle])
    os.close(handle)
    if bootstrap.recv(1)!=b'Y': raise SystemExit(30)
del bootstrap,handle
"""


class DiskError(Exception):
    pass


def validate(cfg):
    if not isinstance(cfg,dict) or set(cfg)-set(DEFAULTS): raise ValueError
    values=DEFAULTS|cfg
    if any(type(v) is not int for v in values.values()): raise ValueError
    if not 64<=values['min_free_mib']<=1048576: raise ValueError
    if values['workspace_mib'] and not 64<=values['workspace_mib']<=8192: raise ValueError
    return values


def add_options(parser):
    parser.add_argument('--disk-mib',type=int,help='本次工作卷硬上限 64–8192 MiB，使用 tmpfs，结束时保存')


def settings(defaults,override):
    cfg=dict(defaults)
    if override is not None:
        if not 64<=override<=8192: raise SystemExit('--disk-mib 范围为 64–8192')
        cfg['workspace_mib']=override
    return validate(cfg)


def low(work,limits,extra=0):
    return shutil.disk_usage(work.parent).free < (limits['min_free_mib']+extra)*MIB


def check(work,limits):
    if low(work,limits,limits['workspace_mib']):
        raise DiskError('剩余空间不足以保存本轮工作并保留磁盘警戒空间')


def exchange(left,right):
    # Atomic replacement on the same local filesystem. Never degrade to delete+copy.
    libc=ctypes.CDLL(None,use_errno=True)
    fn=libc.renameat2
    fn.argtypes=(ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint)
    fn.restype=ctypes.c_int
    if fn(-100,os.fsencode(left),-100,os.fsencode(right),2)!=0:
        raise DiskError('所在文件系统不支持原子交换，原副本未修改')


def signature(st):
    return (st.st_dev,st.st_ino,st.st_mode,st.st_uid,st.st_nlink,st.st_size,st.st_mtime_ns,st.st_ctime_ns)


def tree(fd,maximum,dest=None):
    """Copy or fingerprint an inactive tree, without dereferencing its links."""
    fingerprint=hashlib.sha256()
    used=items=0
    links={}
    root=os.fstat(fd)

    def fail(e): raise e
    for path,dirs,files,src in os.fwalk('.',dir_fd=fd,follow_symlinks=False,onerror=fail):
        if path.count('/')>150: raise DiskError('工作卷目录层级过深')
        dirs.sort()
        for name in sorted(dirs+files):
            entry=os.stat(name,dir_fd=src,follow_symlinks=False)
            if entry.st_dev!=root.st_dev or entry.st_uid!=os.getuid():
                raise DiskError('工作卷中有非本人文件或嵌套挂载')
            items+=1
            if items>300000: raise DiskError('工作卷项目超过三十万项')
            relative=os.path.join(path,name)
            fingerprint.update(os.fsencode(relative)+b'\0'+str(signature(entry)).encode()+b'\n')
            out=dest/relative if dest is not None else None
            if stat.S_ISLNK(entry.st_mode):
                if out: out.symlink_to(os.readlink(name,dir_fd=src))
                continue
            if stat.S_ISDIR(entry.st_mode):
                if out: out.mkdir(mode=0o700)
                continue
            if not stat.S_ISREG(entry.st_mode):
                raise DiskError('工作卷包含特殊文件，未替换原副本')
            if entry.st_nlink>1:
                if not Path(relative).is_relative_to('clashtui/target'):
                    raise DiskError('工作卷中有非构建目录硬链接')
                link=links.setdefault(entry.st_ino,[out,entry.st_nlink,0])
                link[2]+=1
                if link[2]>1:
                    if out: os.link(link[0],out,follow_symlinks=False)
                    continue
            used+=entry.st_size
            if used>maximum: raise DiskError('工作卷文件逻辑总长度超出限额')
            if out:
                with os.fdopen(os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=src),'rb') as source:
                    if signature(os.fstat(source.fileno()))!=signature(entry): raise DiskError('复制时源文件变化')
                    with out.open('xb') as dst:
                        remaining=entry.st_size
                        while remaining:
                            chunk=source.read(min(remaining,1024*1024))
                            if not chunk: raise DiskError('复制时源文件缩短')
                            dst.write(chunk)
                            remaining-=len(chunk)
                        if source.read(1): raise DiskError('复制时源文件增长')
                        if dst.tell()!=entry.st_size or signature(os.fstat(source.fileno()))!=signature(entry):
                            raise DiskError('复制时源文件变化')
                        os.fchmod(dst.fileno(),entry.st_mode&0o777)
                os.utime(out,ns=(entry.st_atime_ns,entry.st_mtime_ns),follow_symlinks=False)
    if any(count!=wanted for _,wanted,count in links.values()):
        raise DiskError('未能验证工作卷内全部硬链接')
    return fingerprint.digest()


@contextlib.contextmanager
def directory(path):
    fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try: yield fd
    finally: os.close(fd)


def persist(work,fd,maximum,initial,verify):
    """Commit after the entire sandbox has stopped. Keep both versions on conflicts."""
    stage=Path(tempfile.mkdtemp(prefix='.pirten-stage-',dir=work.parent))
    complete=False
    try:
        tree(fd,maximum,stage)
        verify(stage)
        complete=True
        verify(work)
        with directory(work) as original:
            if (os.fstat(original).st_ino,tree(original,maximum))!=initial:
                raise DiskError('宿主副本有并发修改，未覆盖')
        exchange(work,stage)
        # Do not remove an unrelated directory even if the original name
        # changed in the short interval between comparison and exchange.
        with directory(stage) as old:
            if (os.fstat(old).st_ino,tree(old,maximum))!=initial:
                raise DiskError('切换时检测到冲突，两份结果都已保留')
        complete=False
    except BaseException:
        if complete:
            rescue=Path(tempfile.mkdtemp(prefix='project-',dir=work.parent))
            stage.rename(rescue)
            print('已保留独立副本',rescue,flush=True)
        raise
    finally:
        if not complete: shutil.rmtree(stage)


@contextlib.contextmanager
def spawn(args,options,work,limits,verify):
    if work is None or not limits['workspace_mib']:
        if work: check(work,limits)
        with subprocess.Popen(args,**options) as child:
            yield child
        return
    check(work,limits)
    verify(work)
    size=limits['workspace_mib']*MIB
    command=args.copy()
    try: index=command.index('--bind')
    except ValueError: raise DiskError('工作区绑定不存在') from None
    if command[index+1:index+3]!=[str(work),'/workspace'] or command.count('--bind')!=1:
        raise DiskError('工作区挂载异常，拒绝降级')
    command[index:index+3]=['--size',str(size),'--perms','0700','--tmpfs','/workspace']
    with contextlib.ExitStack() as stack:
        host,guest=socket.socketpair()
        stack.enter_context(host)
        stack.enter_context(guest)
        pos=command.index('-c',command.index('/usr/bin/python3'))+1
        command[pos]=BOOTSTRAP%guest.fileno()+command[pos]
        with subprocess.Popen(command,pass_fds=(guest.fileno(),),**options) as child:
            guest.close()
            try:
                host.settimeout(30)
                msg,fds,flags,_=socket.recv_fds(host,1,1)
                for handle in fds: stack.callback(os.close,handle)
                if msg!=b'Q' or len(fds)!=1 or flags&socket.MSG_CTRUNC:
                    raise DiskError('受限工作卷创建失败')
                fd=fds[0]
                stats=os.fstatvfs(fd)
                if (not stat.S_ISDIR(os.fstat(fd).st_mode) or stats.f_blocks*stats.f_frsize!=size
                        or os.listdir(fd) or os.fstat(fd).st_dev==work.stat().st_dev):
                    raise DiskError('受限工作卷校验失败')
                with directory(work) as original:
                    initial=(os.fstat(original).st_ino,tree(original,size,Path(f'/proc/self/fd/{fd}')))
                seeded=tree(fd,size)
                host.sendall(b'Y')
                host.close()
            except BaseException:
                child.kill()
                raise
            try:
                yield child
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait()
                if tree(fd,size)!=seeded:
                    if low(work,limits,limits['workspace_mib']):
                        raise DiskError('剩余空间不足，未保存本轮结果，原副本保持不变')
                    persist(work,fd,size,initial,verify)
