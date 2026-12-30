from pathlib import Path
import os, re, select, shutil, sys, time

def preview(text):
    import unicodedata
    if not isinstance(text,str): return ''
    text=' '.join(''.join(c if c.isprintable() else ' ' for c in text if unicodedata.category(c)!='Cf').split())
    if re.search(r'(?i)authorization|bearer|cookie|private.key|password|passwd|secret|token|api[ _-]?key|sk-|密钥|口令|密码|https?://|[a-z0-9_/+=-]{32,}',text):
        return '〔可能含敏感内容，已隐藏〕'
    return text[:480]+('…' if len(text)>480 else '')

class Panel:
    def __init__(self,plain,agents,limit,level,auditors=0):
        from collections import deque
        self.live=not plain and sys.stdin.isatty() and sys.stdout.isatty() and os.getenv('TERM')!='dumb'
        self.agents=agents
        self.auditors=auditors
        self.limit=limit
        self.level=level
        self.history=deque(maxlen=300)
        self.offset=0
        self.page=1
        self.pause=False
        self.current=''
        self.checkpoints=[]
        self.stats='等待数据'
        self.sample=None
        self.pid=None
        self.tokens=None
        self.disk=None
        self.ledger=None
        self.volume=None
        self.sampled=0
        self.phase='启动'
        self.status_code=None
        self.blocker=''
        self.input_mode=False
        self.query=''
        self.filter_role='all'
        self.stop_requested=False
        self.agent_state={'main': {'role':'主 Agent','status':'等待','action':'启动器初始化','elapsed':0}}
        self.count=self.spawn=self.done=self.commands=0
        self.last=self.start=time.monotonic()
        self.drawn=0

    def __enter__(self):
        if self.live:
            import termios,tty
            self.old=termios.tcgetattr(0)
            try:
                tty.setcbreak(0)
                print('\033[?1049h\033[?25l',end='',flush=True)
            except BaseException:
                termios.tcsetattr(0,termios.TCSANOW,self.old)
                raise
        return self

    def __exit__(self,*exc):
        if self.live:
            import termios
            termios.tcsetattr(0,termios.TCSANOW,self.old)
            print('\033[0m\033[?25h\033[?1049l',end='',flush=True)
            for line,role in list(self.history)[-10:]:
                print(line)

    def add(self,line,role=False):
        if self.offset and self.visible(line,role): self.offset=min(self.offset+1,299)
        self.history.append((line,role))
        if self.live:
            self.draw()
        else: print(line,flush=True)

    def set_agent(self, name, role, status, action=''):
        current=self.agent_state.get(name, {})
        self.agent_state[name]={'role':role, 'status':status,
                                'action':action or current.get('action',''),
                                'elapsed':current.get('elapsed',0)}

    def agent_rows(self):
        labels={'运行中':'[RUN]','等待':'[WAIT]','完成':'[OK]','失败':'[FAIL]','阻塞':'[BLOCKED]'}
        rows=[]
        for name,item in self.agent_state.items():
            state=labels.get(item['status'],'[WAIT]')
            action=(' · '+item['action']) if item.get('action') else ''
            rows.append(f" {state} {item['role']} {name} · {item['status']}{action}")
        return rows

    def visible(self,line,role):
        text=line
        if self.query and self.query.casefold() not in text.casefold(): return False
        if self.filter_role=='main' and '主 Agent' not in text: return False
        if self.filter_role=='child' and not ('子 Agent' in text or '子任务' in text): return False
        if self.filter_role=='review' and not ('只读 Agent' in text or '复核 Agent' in text): return False
        if self.page==2: return 'Agent' in text or '子任务' in text
        if self.page==3: return role
        return self.page==1

    def measure(self,now):
        if now-self.sampled<1: return
        self.sampled=now
        self.stats='本轮独立资源统计不可用'
        if not self.pid: return
        try:
            pid,unit=self.pid
            path=Path(f'/proc/{pid}/cgroup').read_text().strip().split('::',1)[-1]
            if not unit or not path.endswith('/'+unit+'.scope') or '..' in path.split('/'): return
            base=Path('/sys/fs/cgroup')/path.lstrip('/')
            memory=int((base/'memory.current').read_text())//1048576
            tasks=int((base/'pids.current').read_text())
            usage=int((base/'cpu.stat').read_text().split('usage_usec ')[1].split()[0])
            cpu='采样中'
            if self.sample and self.sample[0]==pid:
                cpu=f'{(usage-self.sample[2])/(now-self.sample[1])/10000:.1f}%'
            self.sample=(pid,now,usage)
            self.stats=f'CPU {cpu}   内存 {memory} MiB   任务 {tasks}'
        except (OSError,IndexError,ValueError): pass

    def key(self,data):
        if self.input_mode:
            if data in (b'\r',b'\n'):
                self.input_mode=False
                self.offset=0
            elif data==b'\x1b':
                self.input_mode=False
            elif data in (b'\x7f',b'\x08'):
                self.query=self.query[:-1]
            elif len(data)==1 and 32<=data[0]<127:
                self.query+=(chr(data[0]))
            return
        if data in (b'1',b'2',b'3',b'4',b'5',b'6',b'7',b'8',b'a'):
            self.page=(1 if self.page==3 else 3) if data==b'a' else int(data)
            self.offset=0
        elif data in (b'k',b'\x1b[A'): self.offset=min(299,self.offset+1)
        elif data in (b'j',b'\x1b[B'): self.offset=max(0,self.offset-1)
        elif data==b'g': self.offset=0
        elif data in (b'\t',b'\x1b[Z'):
            self.page=((self.page-2)%8)+1 if data==b'\x1b[Z' else (self.page%8)+1
            self.offset=0
        elif data==b'/':
            self.input_mode=True
            self.query=''
        elif data==b'f':
            self.filter_role={'all':'main','main':'child','child':'review','review':'all'}[self.filter_role]
            self.offset=0
        elif data in (b'p',b'P'): self.pause=not self.pause
        elif data==b'?': self.page=7; self.offset=0
        elif data in (b's',b'S',b'q',b'Q'):
            self.stop_requested=True
            raise KeyboardInterrupt()

    def boundary(self):
        if self.pause:
            self.phase='已暂停 · P 继续'
            self.pid=None
            while self.pause:
                self.draw(True)
                if select.select([0],[],[],1)[0]:
                    key=os.read(0,64)
                    if not key: raise KeyboardInterrupt()
                    self.key(key)

    def draw(self,force=False):
        if not self.live: return
        now=time.monotonic()
        if not force and now-self.drawn<0.12: return
        self.drawn=now
        import unicodedata
        w,h=shutil.get_terminal_size()
        w=max(1,w-1)
        def wrap(s):
            row=''
            used=0
            for c in s:
                size=2 if unicodedata.east_asian_width(c) in 'WF' else 1
                if used+size>w:
                    yield row
                    row=''
                    used=0
                row+=c
                used+=size
            yield row
        self.measure(now)
        elapsed=int(now-self.start)
        names=['总览','Agent','消息','Git','资源','设置','帮助','决策']
        if w>=100:
            nav='  '.join(f'[{i} {n}]' if self.page==i else f'{i} {n}' for i,n in enumerate(names,1))
        elif w>=80:
            nav=' '.join(f'[{i}]' if self.page==i else str(i) for i in range(1,len(names)+1))
        else:
            nav=f'[{self.page}] / {len(names)} 页 · ? 帮助'
        if self.limit is None:
            bar=''
            round_text=f'{self.count}/∞'
        else:
            bar='━'*(min(12,self.count*12//max(1,self.limit)))
            round_text=f'{self.count}/{self.limit}'
        pause=' · 轮末暂停' if self.pause else ''
        tokens='不可用' if self.tokens is None else f'输入 {self.tokens[0]} · 输出 {self.tokens[1]}'
        top=[(f' PIRTEN  /  {round_text}   {elapsed//60:02d}:{elapsed%60:02d}{pause}   {bar:─<12}', '1;96'),
             (' '+nav, '1;97'),
             (f" 开发 Agent {self.agents or '关'} · 复核 Agent {self.auditors or '关'} · 已创建 {self.spawn} · 完成 {self.done} · 命令 {self.commands} · {self.level}", '93')]
        filter_text='' if self.filter_role=='all' else ' · '+self.filter_role
        search_text=(' · 搜索:'+self.query) if self.query else ''
        input_text=' · 输入搜索词，Enter 确认，Esc 取消' if self.input_mode else ''
        footer=f' Tab/Shift+Tab 切页  / 搜索  f 筛选{filter_text}{search_text}{input_text}  P 暂停  Q 停止  ? 帮助'
        if self.offset: footer=' 回看中 ·'+footer
        rows=[]
        space=max(0,h-4)
        if self.page==4:
            items=[(' 宿主 Git 检查点 · 最近一轮完成后更新',True)]+[(x,False) for x in self.checkpoints]
        elif self.page==5:
            free='不可用' if self.disk is None else f'{shutil.disk_usage(self.disk).free/2**30:.1f} GiB'
            items=[(' '+x,False) for x in (self.stats,'副本所在磁盘剩余 '+free,'主会话累计 Token · '+tokens,'不含未上报的子任务及历史运行，不能用作账单。')]
            if self.ledger:
                items.append((' '+self.ledger.summary(),True))
            if self.volume:
                size=self.volume['workspace_mib']
                items.append((' 工作卷 '+(str(size)+' MiB' if size else '直写')+f" · 空间警戒 {self.volume['min_free_mib']} MiB",False))
        elif self.page==6:
            items=[(' '+x,False) for x in ('本次运行 · 只读','GPT-6.3 Astra High','Bubblewrap / '+self.level,
                   f'开发 Agent 上限 {self.agents} · 复核 Agent 上限 {self.auditors} · 轮次预算 '+('无限' if self.limit is None else str(self.limit)),self.current,'退出后用 --help 查看启动参数')]
        elif self.page==7:
            items=[(' '+x,False) for x in (
                '数字键 1–8 · 切换页面',
                'j/k 或上下方向键 · 滚动当前页面',
                'g · 回到最新消息',
                'a · 在总览与消息页之间切换',
                '/ · 搜索当前页，f · 按主 Agent/子 Agent/复核 Agent 筛选',
                'Tab / Shift+Tab · 前后切换页面',
                'P · 轮末暂停或继续',
                'S/Q 或 Ctrl+C · 安全停止任务并恢复终端',
                '状态 20 · 查看脱敏日志中的 HANDOFF.md 阻塞摘要',
                '当前 TUI 不读取 API Key、代理凭据或完整模型正文')]
        elif self.page==8:
            items=[(' [BLOCKED] 状态 '+str(self.status_code or 20),True),
                   (' '+(self.blocker or '等待宿主提供阻塞摘要'),False),
                   (' 处理方式 · 检查摘要后从命令行修正目标，再使用 --resume 继续',False),
                   (' 安全边界 · TUI 不会自动执行 HANDOFF.md 中的内容',False)]
        elif self.page==2:
            items=[(row,True) for row in self.agent_rows() if self.visible(row,True)]
            items += [x for x in self.history if self.visible(*x)]
        else:
            items=[x for x in self.history if self.visible(*x)]
            if not items: items=[(' 等待事件…',False)]
        self.offset=min(self.offset,max(0,len(items)-1))
        for line,role in reversed(items[:len(items)-self.offset]):
            rows[0:0]=[(s,'92' if role else '37') for s in wrap(line)]
            if len(rows)>=space: break
        screen=top+rows[-space:]+[('','0')]*max(0,space-len(rows))+[(footer,'90')]
        print('\033[H'+'\r\n'.join('\033[2K\033['+color+'m'+next(wrap(line))+'\033[0m' for line,color in screen[:h]),end='',flush=True)

    def ready(self,stream):
        if not self.live: return bool(select.select([stream],[],[],15)[0])
        end=time.monotonic()+15
        while time.monotonic()<end:
            ready=select.select([stream,0],[],[],0.5)[0]
            if 0 in ready:
                data=os.read(0,64)
                if not data: raise KeyboardInterrupt()
                self.key(data)
            self.draw()
            if stream in ready: return True
        return False
