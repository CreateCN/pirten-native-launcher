"""End-to-end user service test, never call the real keyring or external API."""
import os
from pathlib import Path
import subprocess
import shutil
import sys
import tempfile
import time

os.umask(0o077)
root=Path(__file__).resolve().parent
with tempfile.TemporaryDirectory() as tmp:
    home=Path(tmp)
    state=home/'.local/share/pirten-native'
    state.mkdir(parents=True,mode=0o700)
    shutil.copytree(Path.home()/'.local/share/pirten-native/rust-1.93.1-ubuntu6',state/'rust-1.93.1-ubuntu6')
    (home/'.local/bin').mkdir()
    (home/'.local/bin/codex').symlink_to(Path.home()/'.local/bin/codex')
    config=home/'.config/pirten-native'
    config.mkdir(parents=True)
    (config/'network.toml').write_text('groups=[]\ndomains=[]\n[resources]\nenabled=true\n')
    copies=home/'PirtenCopies'
    copies.mkdir(mode=0o700)
    work=Path(tempfile.mkdtemp(dir=copies,prefix='project-'))
    marker=state/'last-workspace'
    marker.write_text(work.name+'\n')
    marker.chmod(0o600)
    runner=home/'runner.py'
    runner.write_text(f"""import sys,os
from pathlib import Path
os.environ['HOME']=str(Path(__file__).parent)
sys.path.insert(0,{str(root.parent/'src')!r})
from pirten_native import cli
cli.keyring=lambda action:'synthetic'
cli.choose=lambda *args:None
cli.connect=lambda *a,**kw: (_ for _ in ()).throw(OSError())
base_command=cli.command
def command(*args):
    cmd=base_command(*args)
    if args[-1]=='loop':
        cmd[-2]=cmd[-2].replace("srv=bridge('/run/pirten/api.sock')",Path({str(root/'mock.txt')!r}).read_text()).replace('supports_websockets = true','supports_websockets = false')
    return cmd
cli.command=command
cli.entry()
""")
    def run(*args,goal=False):
        cmd=[sys.executable,'-I',str(runner),*args]
        if goal:
            import shlex
            cmd=['script','-qec',shlex.join(cmd),'/dev/null']
        return subprocess.check_output(cmd,input=b'test synthetic milestone\n' if goal else b'',timeout=45).decode()
    def waitfor(text):
        for i in range(100):
            output=run('status','--project','example')
            if text in output: return
            if '已结束' in output: raise AssertionError(output)
            time.sleep(.5)
        raise AssertionError(output)
    try:
        run('projects','name','example',work.name)
        print(run('start','--project','example','--workspace-write','--no-notify','--max-rounds','4','--disk-mib','128','--max-requests','40',goal=True),flush=True)
        waitfor('运行中')
        print(run('pause'),flush=True)
        waitfor('已暂停')
        print(run('resume'),flush=True)
        waitfor('轮次 2')
        print(run('stop'),flush=True)
        assert (state/(work.name+'.session.json')).is_file()
        print(run('start','--continue','--no-notify'),flush=True)
        waitfor('已通过模型复核')
        output=run('attach','--project',work.name)
        assert '宿主检查点' in output and 'test synthetic' not in output
        assert not (state/(work.name+'.session.json')).exists()
        assert '/40' in run('usage','--project','example')
        print('PASS service, status, pause, resume, stop, continue, attach')
    finally:
        subprocess.run(['/usr/bin/systemctl','--user','stop','pirten-native-'+work.name+'.service'],capture_output=True)
