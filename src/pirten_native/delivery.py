"""Build private, locally verified patches between two host recovery commits."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import unicodedata

from .checkpoint import History, locked

LIMIT = 8 * 1024**2
PRIVATE = re.compile(
    r'-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----|\b(?:sk-|gh[pousr]_|github_pat_)[a-zA-Z0-9_-]{16,}'
    r'|\bAKIA[A-Z0-9]{16}|://[^/\s]+:[^/\s]+@|\bbearer\s+[\w.+/-]{8,}'
    r'|(?:password|passwd|secret|api[_-]?key|access[_-]?token|refresh[_-]?token)["\x27]?\s*[:=]\s*["\x27]?[\w.+/-]{6,}',
    re.I)


def validate_path(name):
    parts=name.split('/')
    if (not name.isprintable() or '\\' in name or name != unicodedata.normalize('NFC', name)
            or any(p in ('','.','..') or p.lower().startswith('.env')
                   or p.lower() in {'.git','.ssh','.aws','.gnupg','.codex','.agents','.npmrc',
                                    '.netrc','credentials','auth.json','secrets.json','id_rsa','id_ed25519'}
                   or p.lower().endswith(('.git','.pem','.key','.p12','.pfx','.kdbx'))
                   for p in parts) or PRIVATE.search(name)):
        raise SystemExit('拒绝导出不安全或疑似敏感的路径')


def pair(history, start, end):
    if not history.head(): raise SystemExit('尚无检查点，请先执行 checkpoint create')
    commits=history.git('rev-list','main').splitlines()
    def index(value):
        if not re.fullmatch('[0-9a-f]{7,40}',value):
            raise SystemExit('检查点编号须为 7–40 位十六进制字符')
        hits=[i for i,c in enumerate(commits) if c.startswith(value)]
        if len(hits)!=1: raise SystemExit('检查点不存在或编号不唯一')
        return hits[0]
    last=index(end) if end else 0
    first=index(start) if start else last+1
    if first>=len(commits) or first<=last:
        raise SystemExit('需要两个有先后顺序的检查点，--from 必须更早')
    return commits[first],commits[last]


def checked_patch(history, start, end):
    flags=['diff','--no-color','--no-ext-diff','--no-textconv','--no-renames']
    raw=history.git(*flags,'--numstat','-z',start,end,'--',raw=True)
    if not raw: raise SystemExit('两个检查点内容相同')
    try:
        for row in raw.rstrip(b'\0').decode('utf8').split('\0'):
            added,deleted,name=row.split('\t',2)
            validate_path(name)
            if not (added.isdecimal() and deleted.isdecimal()):
                raise SystemExit('检测到二进制文件，未生成补丁')
        # Bound the captured output before decoding or scanning untrusted content.
        patch=history.git(*flags,'--full-index','--src-prefix=a/','--dst-prefix=b/',
                          start,end,'--',raw=True,limit=LIMIT)
        text=patch.decode('utf8')
    except UnicodeError:
        raise SystemExit('仅支持 UTF-8 文本补丁') from None
    if "\r" in text.replace("\r\n","") or any(not c.isprintable() and c not in '\r\n\t' for c in text):
        raise SystemExit('补丁含不安全控制字符')
    if PRIVATE.search(text):
        raise SystemExit('补丁疑似包含敏感信息，请在本地核查，未输出正文')
    with tempfile.TemporaryDirectory(dir=history.repo.parent) as tmp:
        index=str(Path(tmp)/'index')
        history.git('read-tree',start,index=index)
        history.git('apply','--cached','--whitespace=nowarn','-',data=patch,index=index)
        if history.git('write-tree',index=index)!=history.git('rev-parse',end+'^{tree}'):
            raise SystemExit('补丁重放与目标文件树不匹配')
    return patch


def export(base,work,start,end,patch):
    root=base/'exports'
    root.mkdir(mode=0o700,exist_ok=True)
    if root.is_symlink() or root.stat().st_uid!=os.getuid() or root.stat().st_mode&0o077:
        raise SystemExit('导出目录权限异常')
    dest=Path(tempfile.mkdtemp(prefix=work.name+'-',dir=root))
    try:
        meta=dict(workspace=work.name,base=start,target=end,bytes=len(patch),
                  sha256=hashlib.sha256(patch).hexdigest())
        for name,data in [('changes.patch',patch),('manifest.json',(json.dumps(meta,indent=2)+'\n').encode()),
                          ('SHA256SUMS',(meta['sha256']+'  changes.patch\n').encode())]:
            with (dest/name).open('xb') as f:
                os.fchmod(f.fileno(),0o600)
                f.write(data)
        return dest
    except BaseException:
        shutil.rmtree(dest)
        raise


def manage(action,argv,root,state,last_workspace):
    parser=argparse.ArgumentParser(prog='pirten-native '+action,description='仅比较宿主检查点，默认最近两个。未创建检查点的修改不包含在内。')
    parser.add_argument('--workspace',type=Path)
    parser.add_argument('--from',dest='start',help='较早检查点编号')
    parser.add_argument('--to',dest='end',help='目标检查点编号，默认最新')
    if action=='diff': parser.add_argument('--patch',action='store_true',help='显示经检查的补丁正文，请勿在共享终端使用')
    from . import projects
    projects.selector(parser)
    opt=parser.parse_args(argv)
    projects.select(parser,opt)
    work=opt.workspace.expanduser().absolute() if opt.workspace else last_workspace(root,state)
    if work.parent!=root or not re.fullmatch('project-[a-z0-9_]{8}',work.name) or work.is_symlink():
        parser.error('只能选择 PirtenCopies 下的工作副本')
    with locked(state.parent,work):
        history=History(state.parent,work)
        start,end=pair(history,opt.start,opt.end)
        print(work.name,start[:12],'→',end[:12],'（仅已保存检查点）')
        print(history.git('diff','--no-ext-diff','--no-textconv','--no-renames','--shortstat',start,end))
        if action=='diff' and not opt.patch: return
        patch=checked_patch(history,start,end)
        if action=='diff':
            print(patch.decode(),end='')
        else:
            dest=export(state.parent,work,start,end,patch)
            print('补丁重放校验通过，已导出至',dest)
            print('仅验证检查点间的变更，分享前请人工审阅全部内容。')
