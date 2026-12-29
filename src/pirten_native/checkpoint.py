"""Host-only recovery history. Never run Git against a sandbox-controlled repository."""
import argparse
import fcntl
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from contextlib import contextmanager


@contextmanager
def locked(base, work):
    with (base / (work.name + '.lock')).open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit('副本忙，请先关闭已有会话') from None
        yield


class History:
    def __init__(self, base, work):
        self.work = work
        self.repo = base / 'checkpoints' / work.name
        for path in (base, self.repo.parent, self.repo):
            path.mkdir(mode=0o700, exist_ok=True)
            if path.is_symlink() or path.stat().st_uid != os.getuid() or path.stat().st_mode & 0o077:
                raise SystemExit('检查点目录权限异常')
        if not (self.repo / 'HEAD').exists():
            self.git('init', '--bare', '--quiet', '--initial-branch=main', '--template=', '.')
            (self.repo / 'info').mkdir(exist_ok=True)
            # Keep bytes exact even if the project specifies line endings or filters.
            (self.repo / 'info/attributes').write_text('* -text -crlf -ident -filter -working-tree-encoding\n')

    def git(self, *args, data=None, raw=False, limit=None, index=None):
        env = dict(PATH='/usr/bin:/bin', HOME='/nonexistent', GIT_CONFIG_NOSYSTEM='1',
                   GIT_CONFIG_GLOBAL='/dev/null', GIT_TERMINAL_PROMPT='0', LC_ALL='C')
        if index: env['GIT_INDEX_FILE']=index
        command=['/usr/bin/git', '-c', 'user.name=Pirten Native',
                 '-c', 'user.email=checkpoint@localhost', *args]
        if limit:
            with subprocess.Popen(command,cwd=self.repo,env=env,stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE,stderr=subprocess.DEVNULL) as proc:
                output=proc.stdout.read(limit+1)
                if len(output)>limit:
                    proc.kill()
                    raise SystemExit('补丁超过 8 MiB，请缩小检查点范围')
                if proc.wait(timeout=30): raise SystemExit('无法读取检查点差异')
                return output
        result = subprocess.run(command,cwd=self.repo,env=env,input=data or b'',capture_output=True,timeout=300)
        if result.returncode:
            raise SystemExit('宿主检查点 Git 操作失败，请检查存储空间与检查点目录')
        return result.stdout if raw else result.stdout.decode('utf8').strip()

    def head(self):
        if self.git('for-each-ref', '--format=%(objectname)', 'refs/heads/main'):
            return self.git('rev-parse', 'refs/heads/main')
        return ''

    def save(self, reason, snapshot):
        old = self.head()
        with tempfile.TemporaryDirectory(dir=self.repo.parent) as tmp:
            snapshot(self.work, Path(tmp), recovery=True)
            self.git('read-tree', '--empty')
            self.git('--work-tree='+tmp, 'add', '-f', '--all', '--', '.')
            tree = self.git('write-tree')
        if old and tree == self.git('rev-parse', old+'^{tree}'):
            return old
        parents = ['-p', old] if old else []
        commit = self.git('commit-tree', tree, *parents, '-m', reason)
        self.git('update-ref', 'refs/heads/main', commit, old)
        return commit

    def restore(self, revision):
        if not re.fullmatch('[a-f0-9]{7,40}', revision):
            raise SystemExit('请指定检查点的十六进制编号')
        matches = [c for c in self.git('rev-list', 'main').splitlines() if c.startswith(revision)]
        if len(matches) != 1:
            raise SystemExit('检查点不存在或编号不唯一')
        self.git('read-tree', matches[0])
        dest = Path(tempfile.mkdtemp(prefix='project-', dir=self.work.parent))
        try:
            self.git('--work-tree='+str(dest), 'checkout-index', '--all', '--prefix='+str(dest)+'/')
        except BaseException:
            shutil.rmtree(dest)
            raise
        return dest


def manage(argv, root, state, last_workspace, verify, snapshot):
    parser = argparse.ArgumentParser(prog='pirten-native checkpoint')
    parser.add_argument('action', choices=('list', 'create', 'restore'))
    parser.add_argument('revision', nargs='?')
    parser.add_argument('--workspace', type=Path)
    from . import projects
    projects.selector(parser)
    opt = parser.parse_args(argv)
    projects.select(parser,opt)
    if bool(opt.revision) != (opt.action == 'restore'):
        parser.error('仅 restore 需要一个检查点编号')
    work = opt.workspace.expanduser().absolute() if opt.workspace else last_workspace(root, state)
    if work.parent != root or not re.fullmatch('project-[a-z0-9_]{8}', work.name) or work.is_symlink():
        parser.error('只能选择 PirtenCopies 下的工作副本')
    with locked(state.parent, work):
        h = History(state.parent, work)
        if opt.action == 'list':
            print(h.git('log', '-50', '--format=%h %ci %s', 'main') if h.head() else '尚无检查点')
        elif opt.action == 'create':
            if not work.is_dir():
                parser.error('副本不存在')
            verify(work)
            print('检查点', h.save('manual', snapshot)[:12])
        else:
            dest = h.restore(opt.revision)
            print('已恢复至独立副本，未切换当前目录。运行以下命令打开')
            print('pirten-native --resume --workspace', dest)
