"""Actual kernel limit, normal and interrupted writeback, and concurrent host edits."""
import os
import subprocess
import sys
from pathlib import Path
import tempfile
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from pirten_native import quota,cli

os.umask(0o077)
disk={'workspace_mib':64,'min_free_mib':64}
with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp)
    work=root/'project-abcdefgh'
    work.mkdir()
    (work/'seed').write_text('start')
    (work/'self').symlink_to('seed')
    (work/'clashtui/target').mkdir(parents=True)
    (work/'clashtui/target/file').write_text('artifact')
    os.link(work/'clashtui/target/file',work/'clashtui/target/link')
    command=['/usr/bin/systemd-run','--user','--quiet','--scope','-p','MemoryMax=384M','--',
             '/usr/bin/bwrap','--unshare-user','--unshare-net','--unshare-pid','--unshare-uts',
             '--unshare-ipc','--die-with-parent','--new-session','--clearenv','--cap-drop','ALL',
             '--ro-bind','/usr','/usr','--symlink','usr/lib','/lib','--symlink','usr/lib64','/lib64',
             '--proc','/proc','--dev','/dev','--bind',str(work),'/workspace','--chdir','/workspace',
             '--remount-ro','/','/usr/bin/python3','-I','-c']
    def launch(code):
        return quota.spawn(command+[code],dict(stdout=subprocess.PIPE,text=True),work,disk,cli.verify_resume)

    with launch("""
import os,errno
assert open('self').read()=='start'
assert os.stat('clashtui/target/file').st_nlink==2
with open('fill','wb') as f:
    try: os.posix_fallocate(f.fileno(),0,65*1024**2)
    except OSError as e: assert e.errno==errno.ENOSPC
    else: raise AssertionError('Hard limit missing')
os.unlink('fill')
open('seed','w').write('saved')
""") as child:
        assert child.wait(timeout=15)==0
    assert (work/'seed').read_text()=='saved'
    with launch("import time;open('seed','w').write('interrupt');print('ready',flush=True);time.sleep(60)") as child:
        assert child.stdout.readline().strip()=='ready'
        assert (work/'seed').read_text()=='saved'
        child.terminate()
        child.wait(timeout=5)
    assert (work/'seed').read_text()=='interrupt'
    try:
        with launch("open('seed','w').write('other')") as child:
            assert child.wait(timeout=10)==0
            (work/'seed').write_text('host')
    except quota.DiskError: pass
    else: raise AssertionError('conflict silently overwritten')
    assert (work/'seed').read_text()=='host'
    assert any((p/'seed').read_text()=='other' for p in root.glob('project-*'))
    print('PASS quota, ENOSPC, signal, Cargo links and conflict recovery')
