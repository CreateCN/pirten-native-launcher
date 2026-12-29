"""Integration test with real bwrap/CLI and mock API, including TTY cleanup."""
import os
import pty
import select
import sys
import time
import termios
from pathlib import Path

pid,fd=pty.fork()
if not pid:
    os.environ['TERM']='xterm-256color'
    os.execv(sys.executable,[sys.executable,'-I',str(Path(__file__).with_name('sandbox.py')),'scope'])
data=bytearray()
def pump(seconds):
    until=time.monotonic()+seconds
    while time.monotonic()<until:
        if select.select([fd],[],[],0.1)[0]:
            try: data.extend(os.read(fd,8192))
            except OSError: return
pump(2)
for key in [b'2',b'3',b'5',b'6',b'4',b'1',b'p']:
    os.write(fd,key)
    pump(0.75)
pump(6)
os.write(fd,b'p')
pump(38)
assert os.waitpid(pid,0)[1]==0,bytes(data[-600:])
assert termios.tcgetattr(fd)[3] & termios.ICANON
for label,compact in [('2 Agent','2'),('3 消息','3'),('4 Git','4'),('5 资源','5'),('6 设置','6')]:
    assert (f'[{label}]'.encode() in data or f'[{compact}]'.encode() in data),label
for word in ['已暂停','主 Agent 转述','里程碑复核结束','OK','\033[?1049l']:
    assert word.encode() in data,word
print('Terminal PASS. Live scope stats:',b'MiB' in data)
