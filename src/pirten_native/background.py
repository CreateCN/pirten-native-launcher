"""Per-copy transient user services. Only fixed status messages leave the host."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

from . import checkpoint, session, meter, quota, reviewers

ACTIONS=('start','status','pause','resume','stop','attach')
OUTCOMES={0:'里程碑已通过模型复核',20:'需要人工处理',21:'模型调用失败',
          22:'结果格式异常',23:'会话超时',24:'交接文件异常',26:'轮次预算耗尽',
          27:'连续三轮无新进展，已停止',28:'桌面密钥环不可用或未保存密钥',
          30:'磁盘保护已触发',29:'API 预算耗尽或无法记录用量',130:'任务已停止'}
TEST='桌面通知测试成功'


def notify(code):
    message=TEST if code=='test' else OUTCOMES.get(code,'任务异常结束，请检查状态')
    try:
        return subprocess.run(['/usr/bin/notify-send','--app-name=Pirten Native',
                               '--expire-time=6000','Pirten Native',message],
                              capture_output=True,timeout=5).returncode==0
    except (OSError,subprocess.TimeoutExpired):
        return False


def systemctl(unit,action):
    result=subprocess.run(['/usr/bin/systemctl','--user',action,unit],timeout=40,capture_output=True)
    if action=='is-active':
        if result.returncode not in (0,3,4):
            raise SystemExit('无法访问 systemd 用户服务')
        return result.stdout.strip() in (b'active',b'activating',b'deactivating',b'reloading')
    if result.returncode:
        raise SystemExit('用户服务操作失败')


class Job:
    def __init__(self,base,work):
        self.work=work
        self.base=base
        self.unit='pirten-native-'+work.name+'.service'
        self.file=base/(work.name+'.job.json')
        self.pause=base/(work.name+'.pause')
        self.journal=base/(work.name+'.session.json')
        self.log=''
        self.round=0

    def update(self,stage,code=None):
        session.write(self.file,dict(stage=stage,code=code,log=self.log,round=self.round))

    def boundary(self):
        if self.pause.exists():
            self.update('已暂停')
            while self.pause.exists():
                time.sleep(0.5)
        self.update('运行中')

    def inspect(self,follow):
        offset=0
        previous=None
        while True:
            active=systemctl(self.unit,'is-active')
            if not self.file.exists():
                print('暂无后台记录')
                return
            record=json.loads(self.file.read_bytes())
            stage=record['stage']
            if stage not in ('启动中','运行中','已暂停','已结束'): raise SystemExit('状态异常')
            if not active and stage!='已结束': stage='服务未运行，检查续跑记录'
            if active and self.pause.exists() and stage=='运行中': stage='等待轮末暂停'
            code=record['code']
            message=(OUTCOMES.get(code,'任务异常结束')+f'（状态 {int(code)}）') if code is not None else ''
            status=f'{self.work.name} · {stage} · 轮次 {int(record["round"])} · {message}'
            if status!=previous:
                print(status,flush=True)
                previous=status
            name=record['log']
            if name and re.fullmatch('[a-zA-Z0-9_-]+[.]log',name):
                log=self.base/'loop-logs'/name
                if not follow: print('事件日志',log)
                elif log.is_file() and not log.is_symlink():
                    with log.open('rb') as stream:
                        stream.seek(offset)
                        data=stream.read(2100000)
                        for line in data.splitlines(keepends=True):
                            if not line.endswith(b'\n'): break
                            offset+=len(line)
                            text=line.decode('utf8','replace').strip()
                            if text.isprintable(): print(text,flush=True)
            if not follow or not active: return
            time.sleep(1)


def service_args(job,options):
    args=['/usr/bin/systemd-run','--user','--quiet','--collect','--unit='+job.unit,
          '-p','Type=exec','-p','Restart=no','-p','UMask=0077','-p','LimitCORE=0',
          '-p','StandardOutput=null','-p','StandardError=null','-p','TimeoutStopSec=15',
          '--','/usr/bin/python3','-I',str(Path(sys.argv[0]).resolve()),
          '_worker','--workspace',str(job.work)]
    if options.no_notify: args.append('--no-notify')
    if options.disk_mib is not None: args.extend(['--disk-mib',str(options.disk_mib)])
    for name,value in meter.overrides(options).items():
        args.extend(['--'+name.replace('_','-'),
                     'unlimited' if name=='max_requests' and value==0 else str(value)])
    if options.unlimited_rounds: args.append('--unlimited-rounds')
    elif options.max_rounds: args.extend(['--max-rounds',str(options.max_rounds)])
    return args


def dispatch(cli,action,argv):
    parser=argparse.ArgumentParser(prog='pirten-native '+action)
    parser.add_argument('--workspace',type=Path,help='已有副本，默认上次副本')
    if action in ('start','_worker'):
        meter.add_options(parser)
        quota.add_options(parser)
        parser.add_argument('--no-notify',action='store_true')
        round_options=parser.add_mutually_exclusive_group()
        round_options.add_argument('--max-rounds',type=int)
        round_options.add_argument('--unlimited-rounds',action='store_true')
    if action=='start':
        reviewers.add_options(parser)
        parser.add_argument('--continue',dest='continuing',action='store_true')
        parser.add_argument('--workspace-write',action='store_true')
        parser.add_argument('--subagents',nargs='?',type=int,const=2,choices=range(1,5))
    from . import projects
    projects.selector(parser)
    options=parser.parse_args(argv)
    projects.select(parser,options)
    if os.getuid()==0 or os.getuid()!=os.geteuid(): raise SystemExit('请用普通用户运行')
    os.umask(0o077)
    root=Path.home().resolve()/'PirtenCopies'
    base=Path.home()/'.local/share/pirten-native'
    for folder in (base,root):
        if folder.is_symlink() or not folder.is_dir() or folder.stat().st_uid!=os.getuid() or folder.stat().st_mode&0o077:
            raise SystemExit('副本或状态目录权限异常')
    state=base/'last-workspace'
    work=options.workspace.expanduser().absolute() if options.workspace else cli.last_workspace(root,state)
    if work.parent!=root or not re.fullmatch('project-[a-z0-9_]{8}',work.name) or work.is_symlink():
        raise SystemExit('只接受已生成的工作副本')
    job=Job(base,work)
    if action in ('status','attach'):
        return job.inspect(action=='attach')
    if action in ('pause','resume','stop'):
        if not systemctl(job.unit,'is-active'): raise SystemExit('当前没有运行中的后台任务')
        if action=='stop':
            systemctl(job.unit,'stop')
            print('后台服务已停止，保留未完成记录')
        elif action=='pause':
            job.pause.touch(mode=0o600)
            print('已请求轮末暂停')
        else:
            job.pause.unlink(missing_ok=True)
            print('已取消暂停')
        return
    if options.max_rounds is not None and not 2<=options.max_rounds<=30:
        parser.error('--max-rounds 范围 2–30')
    quota.settings(quota.DEFAULTS,options.disk_mib)
    overrides=meter.overrides(options)
    if action=='_worker':
        code=1
        try:
            args=['--loop','--continue','--workspace',str(work),'--plain','--no-messages','--no-notify']
            if options.unlimited_rounds: args.append('--unlimited-rounds')
            elif options.max_rounds: args.extend(['--max-rounds',str(options.max_rounds)])
            if options.disk_mib is not None: args.extend(['--disk-mib',str(options.disk_mib)])
            for name,value in overrides.items():
                args.extend(['--'+name.replace('_','-'),
                             'unlimited' if name=='max_requests' and value==0 else str(value)])
            code=cli.main(args,job)
            return code
        except quota.DiskError:
            code=30
            return code
        except KeyboardInterrupt:
            code=130
            return code
        finally:
            job.update('已结束',code)
            if not options.no_notify: notify(code)
    if not work.is_dir() or work.is_mount(): parser.error('副本不存在或为挂载点')
    from types import SimpleNamespace
    config=SimpleNamespace(config=None,init_config=False,disk_mib=options.disk_mib)
    cli.policy(config,parser)
    try: meter.validate(config.budget|overrides, allow_unlimited=True)
    except ValueError as e: parser.error(str(e))
    quota.check(work,config.disk)
    if systemctl(job.unit,'is-active'): parser.error('该副本已有后台任务')
    with checkpoint.locked(base,work):
        cli.verify_resume(work)
        if options.continuing:
            saved=session.load(job.journal,work)
            if options.isolated_agents and options.isolated_agents!=saved.get('auditors',0): parser.error('续跑沿用独立审查设置')
            if options.workspace_write and not saved['restricted']: parser.error('原任务为完全权限')
            if options.subagents and options.subagents!=saved['agents']: parser.error('续跑沿用子 Agent 设置')
            saved_unlimited=saved.get('unlimited',False)
            if options.max_rounds is not None and saved_unlimited: parser.error('无限轮次任务不能改为有限轮次')
            if (not saved_unlimited and not options.unlimited_rounds and
                    options.max_rounds is not None and options.max_rounds<=saved['used']):
                parser.error('请提高总轮次预算')
            print('沿用原任务权限','workspace-write' if saved['restricted'] else '沙盒内完全权限')
        else:
            if not sys.stdin.isatty(): parser.error('新目标需要交互式终端')
            if job.journal.exists() and input('有未完成任务。用 start --continue 续跑，输入 NEW 替换：')!='NEW': return
            if not options.workspace_write: print('注意：沙盒内完全权限，可删除副本和消耗 API 额度。')
            goal=input('里程碑和验收条件（私有文件明文暂存，请勿输入凭据）：').strip()
            if not goal: return
            if not goal.isprintable() or len(goal)>2000: parser.error('目标必须为 2000 字以内的单行文本')
            history=checkpoint.History(base,work)
            session.start(job.journal,work,goal,None if options.unlimited_rounds else (options.max_rounds or 8),options.workspace_write,
                          options.subagents or 0,history.save('baseline',cli.snapshot),
                          disk=config.disk,overrides=overrides,auditors=options.isolated_agents or 0)
        job.pause.unlink(missing_ok=True)
        job.update('启动中')
        cli.remember_workspace(state,work)
        result=subprocess.run(service_args(job,options),capture_output=True,timeout=30)
        if result.returncode:
            job.update('已结束',1)
            raise SystemExit('启动失败，记录已保留。请检查用户服务')
    print('已提交后台服务',work.name,'· 运行 pirten-native status 检查实际状态')
