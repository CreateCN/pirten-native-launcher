"""Launcher-managed read-only reviewers, separate from native same-sandbox subagents."""
import json
import os
import subprocess
import time

from .tui import preview

ROLES=('行为与验收条件','错误路径与测试覆盖','安全与隐私边界','兼容性与维护成本')


def add_options(parser):
    parser.add_argument('--isolated-agents',type=int,nargs='?',const=2,choices=range(1,5),
                        help='在复核轮依次启动独立只读审查 Agent，可与 --subagents 同用')


def command(original,work,index):
    args=original.copy()
    if args[-1]!='loop' or args.count('--bind')!=1:
        raise SystemExit('审查沙盒参数异常')
    i=args.index('--bind')
    if args[i+1:i+3]!=[str(work),'/workspace']: raise SystemExit('审查工作目录异常')
    args[i]='--ro-bind'
    if '/run/pirten/web.sock' in args:
        j=args.index('/run/pirten/web.sock')
        if args[j-2]!='--ro-bind': raise SystemExit('审查代理参数异常')
        del args[j-2:j+1]
    args[-1]='audit'
    args.append(str(index))
    return args


def parse(raw):
    try:
        msg=json.loads(raw)
        if (set(msg)!={'status','evidence'} or msg['status'] not in ('complete','continue','blocked')
            or not isinstance(msg['evidence'],str) or not msg['evidence'].strip()):
            raise ValueError
        return msg['status'],preview(msg['evidence'])
    except (KeyError,ValueError,TypeError,RecursionError):
        return 'error',''


def run(args,env,guard,number,count,goal,panel,show,hide):
    """Run serially to keep the configured resource envelope. Fail closed."""
    if not guard: raise SystemExit('独立审查需要宿主预算与访问控制')
    summaries=[]
    veto=False
    for index,role in enumerate(ROLES[:count],1):
        if guard.ledger.reached(): return 29,[],True
        command_args=command(args,guard.work,index)
        if index==1: panel.spawn=panel.done=panel.commands=0
        panel.phase=f'独立审查 {index}/{count}'
        panel.count=number
        panel.pid=None
        panel.set_agent('reviewer-'+str(index),'复核 Agent '+str(index),'运行中',role)
        show(f'只读 Agent {index} · {role}')
        payload=json.dumps(dict(role=role,goal=goal),ensure_ascii=False).encode()+b'\n'
        raw=bytearray()
        started=time.monotonic()
        with guard.process(command_args,number,readonly=True,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL,env=env,cwd='/',close_fds=True,bufsize=0) as proc:
            panel.spawn+=1
            try:
                with memoryview(payload) as data:
                    sent=0
                    while sent<len(data): sent+=proc.stdin.write(data[sent:])
                proc.stdin.close()
            except BrokenPipeError: return 21,[],True
            while True:
                if time.monotonic()-started>600: return 23,[],True
                if not panel.ready(proc.stdout):
                    show(f'只读 Agent {index} 正在检查')
                    continue
                data=os.read(proc.stdout.fileno(),4096)
                if not data: break
                raw.extend(data)
                if len(raw)>16384: return 22,[],True
            code=proc.wait(timeout=10)
            if guard.stop_code: return guard.stop_code,[],True
            if guard.ledger.active.denied.is_set(): return 29,[],True
            if code: return code if code in (20,21,22,23) else 21,[],True
        status,text=parse(raw)
        if status=='error': return 22,[],True
        panel.done+=1
        panel.set_agent('reviewer-'+str(index),'复核 Agent '+str(index),
                        '完成' if status=='complete' else ('阻塞' if status=='blocked' else '等待'),
                        {'complete':'未发现阻塞','continue':'要求修正','blocked':'无法核实'}[status])
        if not hide: panel.add(f'  › 只读 Agent {index}  {text}',True)
        show(f'只读 Agent {index} · '+{'complete':'未发现阻塞','continue':'要求修正','blocked':'无法核实'}[status])
        if status=='blocked': return 20,[],True
        if status=='continue': veto=True
        summaries.append(dict(role=role,status=status,summary=text))
    return 0,summaries,veto
