"""Private, atomic host journal for one unfinished milestone per work copy."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile


def digest(work):
    try:
        fd = os.open(work/'HANDOFF.md', os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    with os.fdopen(fd,'rb') as f:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > 262144:
            raise SystemExit('交接文件不安全')
        content = f.read(262145).strip()
        if not content or len(content) > 262144:
            raise SystemExit('交接文件为空或过长')
        return hashlib.sha256(content).hexdigest()


def write(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(json.dumps(data, ensure_ascii=False).encode())
            f.flush()
            os.fsync(f.fileno())
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def load(path, work):
    try:
        st = path.lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or st.st_uid!=os.getuid() or st.st_mode&0o077 or st.st_size>32768:
            raise ValueError
        data = json.loads(path.read_bytes())
        unlimited = data.get('unlimited', False)
        if (data['workspace'] != work.name or data['schema'] != 1 or
            type(data['restricted']) is not bool or type(data['review']) is not bool or
            type(unlimited) is not bool or
            type(data.get('auditors',0)) is not int or not 0<=data.get('auditors',0)<=4 or
            type(data['agents']) is not int or not 0 <= data['agents'] <= 4 or
            type(data['limit']) is not int or
            (unlimited and data['limit'] != 0) or
            (not unlimited and not 2 <= data['limit'] <= 30) or
            type(data['used']) is not int or not 0 <= data['used'] or
            (not unlimited and data['used'] > data['limit']) or
            not isinstance(data['goal'],str) or not data['goal'].isprintable() or not 1<=len(data['goal'])<=2000 or
            not re.fullmatch('[0-9a-f]{40}', data['head']) or
            not isinstance(data['seen'],list) or not all(re.fullmatch('[0-9a-f]{64}',x) for x in data['seen'])):
            raise ValueError
        return data
    except FileNotFoundError:
        raise SystemExit('此副本没有可继续的里程碑') from None
    except (ValueError, KeyError, TypeError, RecursionError):
        raise SystemExit('续跑记录无效或权限异常') from None


def start(path, work, goal, limit, restricted, agents, head, *, disk=None, overrides=None, auditors=0):
    if re.search(r'(?i)bearer\s+\S+|sk-[\w-]{12,}|BEGIN .*PRIVATE KEY|(?:token|api[_ -]?key|password|密钥|密码)\s*[:=：]\s*\S+',goal):
        raise SystemExit('目标疑似包含凭据，未保存。请移除后重试')
    before = digest(work)
    unlimited = limit is None
    data = dict(schema=1,workspace=work.name,goal=goal,limit=0 if unlimited else limit,
                unlimited=unlimited,used=0,restricted=restricted,
                agents=agents,auditors=auditors,review=False,head=head,seen=[before] if before else [])
    if disk: data['disk']=disk
    if overrides: data['pending_limits']=overrides
    write(path,data)
    return data
