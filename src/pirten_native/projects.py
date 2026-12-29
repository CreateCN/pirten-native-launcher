"""Local aliases for existing copies. Never traverse project contents for listing."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import stat

from . import session

ID = re.compile(r'project-[a-z0-9_]{8}')
LABEL = re.compile(r'[^\W_][\w.-]{0,39}')


def private(path):
    return (not path.is_symlink() and path.is_dir() and path.stat().st_uid==os.getuid()
            and not path.stat().st_mode & 0o077 and not path.is_mount())


def locations():
    if os.getuid()==0 or os.getuid()!=os.geteuid():
        raise SystemExit('请用普通用户运行')
    root=Path.home().resolve()/'PirtenCopies'
    base=Path.home()/'.local/share/pirten-native'
    if not private(root) or not private(base):
        raise SystemExit('副本或状态目录不存在、为挂载点或权限异常')
    return root,base


def valid(name):
    return isinstance(name,str) and LABEL.fullmatch(name) and not name.lower().startswith('project-')


def aliases(base):
    path=base/'projects.json'
    try:
        st=path.lstat()
        if (not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or st.st_uid!=os.getuid()
                or st.st_mode & 0o077 or st.st_size>1048576):
            raise ValueError
        data=json.loads(path.read_bytes())
        if not isinstance(data,dict) or not all(valid(k) and isinstance(v,str) and ID.fullmatch(v)
                                                 for k,v in data.items()):
            raise ValueError
        if len(set(data.values()))!=len(data): raise ValueError
        return data
    except FileNotFoundError:
        return {}
    except (ValueError,RecursionError):
        raise SystemExit('项目别名记录损坏或权限异常，未更改') from None


def resolve(name):
    root,base=locations()
    ident=name if ID.fullmatch(name) else aliases(base).get(name)
    if not ident or not private(root/ident):
        raise SystemExit('找不到可用副本，请运行 pirten-native projects list')
    return root/ident


def selector(parser):
    parser.add_argument('--project',help='使用已有副本的别名或 project-编号，不能与 --workspace 同用')


def select(parser,opts):
    if opts.project is not None:
        if opts.workspace is not None: parser.error('--project 与 --workspace 不能同时指定')
        opts.workspace=resolve(opts.project)


def busy(base,ident):
    try:
        with (base/(ident+'.lock')).open('rb') as f:
            fcntl.flock(f,fcntl.LOCK_SH|fcntl.LOCK_NB)
    except FileNotFoundError: return False
    except BlockingIOError: return True
    return False


def rows(root,base,labels,last_workspace):
    try: current=last_workspace(root,base/'last-workspace')
    except SystemExit: current=None
    names={ident:name for name,ident in labels.items()}
    for ident in sorted(set(names)|{p.name for p in root.iterdir() if ID.fullmatch(p.name)}):
        work=root/ident
        status='不可用' if not private(work) else ('占用中' if busy(base,ident) else '空闲')
        if (base/(ident+'.session.json')).is_file(): status+=' · 有续跑记录'
        yield (work==current,ident,names.get(ident,''),status)


def manage(argv,remember,last_workspace,expected=None):
    parser=argparse.ArgumentParser(prog='pirten-native projects')
    sub=parser.add_subparsers(dest='action',required=True)
    sub.add_parser('list',help='列出安全副本、当前选择、锁和续跑记录')
    sub.add_parser('use',help='切换默认副本，不启动任务').add_argument('target')
    name=sub.add_parser('name',help='绑定别名或重命名，默认选择当前副本')
    name.add_argument('alias')
    name.add_argument('target',nargs='?')
    sub.add_parser('forget',help='仅删除别名，保留全部文件').add_argument('alias')
    opts=parser.parse_args(argv)
    os.umask(0o077)
    root,base=locations()
    state=base/'last-workspace'
    with (base/'projects.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        labels=aliases(base)
        if expected is not None and labels!=expected:
            parser.error('项目已被其他进程改名，请刷新后重试')
        if opts.action=='list':
            print('当前  副本编号           别名  状态')
            for current,ident,name,status in rows(root,base,labels,last_workspace):
                print(' *   ' if current else '     ',ident,name or '—',status)
            return
        if opts.action=='forget':
            if opts.alias not in labels: parser.error('别名不存在')
            del labels[opts.alias]
            session.write(base/'projects.json',labels)
            print('已移除别名，未删除副本')
            return
        work=resolve(opts.target) if opts.target is not None else last_workspace(root,state)
        if not private(work): parser.error('副本不安全')
        if opts.action=='use':
            remember(state,work)
            if last_workspace(root,state)!=work: parser.error('切换失败')
            print('默认副本',work.name)
            return
        if not valid(opts.alias):
            parser.error('别名限 1–40 位，以文字或数字开头，可含点、下划线或短横线，不使用 project- 前缀')
        if labels.get(opts.alias,work.name)!=work.name: parser.error('别名已绑定其他副本')
        labels={k:v for k,v in labels.items() if v!=work.name}
        labels[opts.alias]=work.name
        if len(json.dumps(labels).encode())>1048576: parser.error('别名记录过大')
        session.write(base/'projects.json',labels)
        print(opts.alias,'→',work.name)
