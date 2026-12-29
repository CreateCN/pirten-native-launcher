import runpy,sys,tempfile,subprocess,os
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import pirten_native.cli as cli
mod=vars(cli)
with tempfile.TemporaryDirectory(dir='.') as d:
    run=Path(d).resolve()
    work=run/'project-test'
    work.mkdir(mode=0o700)
    for name,v in dict(passwd=f'agent:x:{os.getuid()}:{os.getgid()}:agent:/home/agent:/bin/bash\n',group=f'agent:x:{os.getgid()}:agent\n',hosts='127.0.0.1 localhost\n',**{'nsswitch.conf':'hosts: files\n','api.sock':''}).items(): (run/name).write_text(v)
    args=mod['command'](mod['binary'](),work,run,'loop')
    args[-2]=args[-2].replace("srv=bridge('/run/pirten/api.sock')",Path(__file__).with_name('mock.txt').read_text()).replace('supports_websockets = true','supports_websockets = false')
    clean={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8'}
    if 'scope' in sys.argv:
        clean['XDG_RUNTIME_DIR']='/run/user/'+str(os.getuid())
        args=['/usr/bin/systemd-run','--user','--scope','--quiet','-p','TasksMax=1024','--']+args
    plain='plain' in sys.argv
    hide='hide' in sys.argv
    code=mod['run_milestone'](args,clean,'test',2,work,run/'state',True,0 if hide else 2,plain,hide)
    log=next((run/'loop-logs').glob('*.log')).read_text()
    assert '验证完成' not in log and '子任务验证通过' not in log and '子任务汇总' not in log
    assert ('子 Agent 已创建' in log)==(not hide),log
    assert '里程碑复核结束' in log and code==0,log
    print('OK')
