"""Process lifetime and host-side guardrails shared by interactive and loop modes."""
import contextlib
import subprocess
import threading

from . import meter, quota


class Runtime:
    def __init__(self, api, web, ledger, work=None, disk=None, verify=None):
        self.work=work
        self.disk=disk or quota.DEFAULTS.copy()
        self.verify=verify
        self.api=api
        self.web=web
        self.ledger=ledger
        self.stop_code=0

    def begin(self,progress):
        if self.work:
            if progress.get('disk'):
                try: previous=quota.validate(progress['disk'])
                except ValueError: raise quota.DiskError('续跑磁盘配置异常') from None
                self.disk['min_free_mib']=max(previous['min_free_mib'],self.disk['min_free_mib'])
                if previous['workspace_mib'] and not self.disk['workspace_mib']:
                    self.disk['workspace_mib']=previous['workspace_mib']
            quota.check(self.work,self.disk)
            progress['disk']=self.disk
        if 'pending_limits' in progress:
            try: saved=meter.validate(self.ledger.settings|progress['pending_limits'], allow_unlimited=True)
            except (TypeError,ValueError): raise SystemExit('续跑预算异常') from None
            self.ledger.settings=saved
            del progress['pending_limits']
        self.ledger.begin(progress)

    @contextlib.contextmanager
    def process(self,args,number,readonly=False,**options):
        self.stop_code=0
        with self.ledger.round(number,self.api,None if readonly else self.web) as permit:
            launch=quota.spawn(args,options,None if readonly else self.work,self.disk,self.verify)
            with launch as child:
                stop=threading.Event()
                def supervise():
                    while not stop.wait(.25):
                        if self.work and quota.low(self.work,self.disk):
                            self.stop_code=30
                        if self.ledger.failure.is_set() or permit.denied.is_set():
                            self.stop_code=29
                        if self.stop_code:
                            child.terminate()
                            if not stop.wait(3): child.kill()
                            return
                monitor=threading.Thread(target=supervise,daemon=True)
                monitor.start()
                try:
                    yield child
                finally:
                    stop.set()
                    monitor.join(2)
                    if self.ledger.failure.is_set() or permit.denied.is_set():
                        self.stop_code=29
                    if child.poll() is None:
                        child.terminate()
                        try: child.wait(timeout=3)
                        except subprocess.TimeoutExpired: child.kill()


def process(runtime,args,number,**options):
    if runtime is None: return subprocess.Popen(args,**options)
    return runtime.process(args,number,**options)
