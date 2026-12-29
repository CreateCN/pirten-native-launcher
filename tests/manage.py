"""Exercise the packaged curses editor via a real PTY without user state."""
import json
import os
from pathlib import Path
import pty
import select
import subprocess
import tempfile
import termios
import time
import tomllib

app=Path(__file__).resolve().parents[1]/'dist/pirten-native'


def check(home):
    env=dict(HOME=str(home),PATH='/usr/bin:/bin',TERM='xterm-256color',LANG='C.UTF-8')
    base=home/'.local/share/pirten-native'
    base.mkdir(mode=0o700,parents=True)
    root=home/'PirtenCopies'
    root.mkdir(mode=0o700)
    for letter in 'ab': (root/('project-'+letter*8)).mkdir(mode=0o700)
    subprocess.run([app,'--init-config'],env=env,check=True,stdout=subprocess.DEVNULL)
    config=home/'.config/pirten-native/network.toml'
    raw=config.read_bytes()
    child,fd=pty.fork()
    if not child:
        termios.tcsetwinsize(0,(24,100))
        os.execve(app,[str(app),'manage'],env)
    buf=bytearray()
    def drive(keys='',expect=None):
        if keys: os.write(fd,keys.encode())
        start=len(buf)
        end=time.monotonic()+(4 if expect else 0.18)
        while time.monotonic()<end:
            if select.select([fd],[],[],0.05)[0]:
                try: data=os.read(fd,8192)
                except OSError: break
                if not data: break
                buf.extend(data)
                if expect and expect.encode() in buf[start:]: return
        if expect: raise AssertionError((expect,bytes(buf[-280:])))
    try:
        drive(expect='管理中心')
        drive('jn','项目别名')
        drive('开发二号\n','开发二号')
        drive('\n')
        assert json.loads((base/'projects.json').read_bytes())=={'开发二号':'project-bbbbbbbb'}
        assert (base/'last-workspace').read_text()=='project-bbbbbbbb\n'
        drive('dn')
        assert json.loads((base/'projects.json').read_bytes())
        drive('2','proxy.mode')
        drive('\n\x15github,rust\n','未保存')
        drive('j\n\x15127.0.0.1\n','精确公网')
        drive('3','resources.enabled')
        drive('4','budget.')
        drive('\n\x1517\n')
        drive('sn')
        assert config.read_bytes()==raw
        drive('sy','已备份')
        cfg=tomllib.loads(config.read_text())
        assert cfg['groups']==['github','rust']
        assert cfg['domains']==tomllib.loads(raw.decode())['domains']
        assert cfg['budget']['requests_per_round']==17
        saved=config.read_bytes()
        assert next((config.parent/'backups').iterdir()).read_bytes()==raw
        termios.tcsetwinsize(fd,(10,40))
        drive('2jj')
        drive('4\n\x158\n')
        drive('qy')
        end=time.monotonic()+3
        while time.monotonic()<end:
            pid,status=os.waitpid(child,os.WNOHANG)
            if pid:
                child=None
                assert status==0,status
                break
            drive()
        assert child is None
        assert config.read_bytes()==saved
        assert termios.tcgetattr(fd)[3] & termios.ICANON
        assert b'\x1b[?1049l' in buf
        assert len(list(root.iterdir()))==2
        print('PASS manager PTY Chinese editing, select, cancel, validate, 40x10, backup and terminal restore')
    finally:
        if child:
            os.kill(child,9)
            os.waitpid(child,0)
        os.close(fd)


with tempfile.TemporaryDirectory() as temp:
    check(Path(temp))
