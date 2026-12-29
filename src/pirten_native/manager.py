"""Offline project picker and policy editor. No keyring, gateway or Codex access."""
import argparse
import contextlib
import curses
import io
import os
import sys
import unicodedata

from . import meter, projects, settings

PAGES=('项目','网络','资源','预算')
HINTS={
    'groups':'预设组 · github go npm pypi rust，逗号分隔，留空禁用',
    'domains':'额外 HTTPS 443 精确域名，用逗号分隔，不接受 IP 或通配符',
    'proxy.mode':'auto 检测 · proxy 指定代理 · direct 直连',
    'proxy.url':'上游地址 · 限本机且不含凭据，清空后自动检测',
    'proxy.remote_dns':'true 由上游解析，适用于 Fake-IP · false 使用本地 DNS',
    'proxy.fallback_direct':'true 允许 auto 启动探测失败时直连，建议 false',
    'routing.pirten':'API 路由 · auto 继承，proxy 强制代理，direct 直连',
    'routing.web':'白名单路由 · auto 继承，proxy 强制代理，direct 直连',
    'resources.enabled':'使用 systemd 用户 scope 限制资源 · true 或 false',
    'resources.memory_mib':'内存上限 MiB',
    'resources.swap_mib':'交换空间上限 MiB，0 禁用交换',
    'resources.cpu_percent':'CPU 上限百分比，100 代表一个逻辑核心',
    'resources.tasks':'最大进程和线程总数',
    'disk.workspace_mib':'0 直写，64–8192 MiB 启用内存卷。断电可能丢失本轮修改',
    'disk.min_free_mib':'宿主机可用空间警戒值 MiB，至少 64',
    'budget.requests_per_round':'每轮 API 请求上限，含重试和所有 Agent',
    'budget.max_requests':'本次里程碑累计请求上限',
    'budget.max_tokens':'用量停止阈值，0 关闭。依赖上游报告',
    'budget.max_cost_cents':'估价阈值（分），须先填入两项单价。0 关闭',
    'budget.input_cents_per_million':'每百万输入 Token 单价（分）',
    'budget.output_cents_per_million':'每百万输出 Token 单价（分）',
}


def display(item):
    if isinstance(item,list): return ', '.join(item)
    if isinstance(item,bool): return 'true' if item else 'false'
    return str(item)


def clip(text,width,tail=False):
    chars=[]
    for c in reversed(text) if tail else text:
        if not c.isprintable(): continue
        width-=2 if unicodedata.east_asian_width(c) in 'WF' else 1
        if width<0: break
        chars.append(c)
    return ''.join(reversed(chars) if tail else chars)


class Manager:
    def __init__(self,remember,last):
        self.remember,self.last=remember,last
        self.root,self.base=projects.locations()
        self.page=self.pos=0
        self.message=''
        self.reload()

    def reload(self):
        self.original,self.raw=settings.load()
        self.data=self.original
        self.refresh()

    def refresh(self):
        self.names=projects.aliases(self.base)
        self.items=list(projects.rows(self.root,self.base,self.names,self.last))

    def fields(self):
        prefixes=[(),('groups','domains','proxy.','routing.'),('resources.','disk.'),('budget.',)]
        return [key for key in settings.FIELDS if key.startswith(prefixes[self.page])]

    def lines(self):
        if not self.page:
            return [('★' if active else ' ')+' '+ident+'  '+(name or '—')+'  '+status
                    for active,ident,name,status in self.items]
        return [('● ' if settings.value(self.original,k)!=settings.value(self.data,k) else '  ')+
                k+'  '+(display(settings.value(self.data,k)) or '〈空〉') for k in self.fields()]

    def project_hint(self):
        if not self.items: return '先用 --prepare --workspace 目录 创建工作副本'
        ident=self.items[self.pos][1]
        try: return meter.summary(meter.read(self.base/(ident+'.loop.usage.json')))
        except FileNotFoundError: return '★ 默认副本 · 切换和改名立即生效，不启动会话'
        except (OSError,SystemExit): return '用量记录不可用'

    def put(self,row,text,style=0):
        height,width=self.win.getmaxyx()
        if not 0<=row<height: return
        with contextlib.suppress(curses.error):
            self.win.addstr(row,0,clip(' '+text,width-1),style)

    def draw(self):
        win=self.win
        height,_=win.getmaxyx()
        win.erase()
        dirty=self.data!=self.original
        self.put(0,'PIRTEN  /  管理中心'+('   ● 未保存' if dirty else '   本地'),self.title)
        nav='  '.join(f'[{i} {label}]' if self.page==i-1 else f'{i} {label}' for i,label in enumerate(PAGES,1))
        self.put(1,nav,curses.A_BOLD)
        lines=self.lines()
        self.pos=min(self.pos,max(0,len(lines)-1))
        rows=max(1,height-7)
        start=max(0,min(len(lines)-rows,self.pos-rows//2))
        for n,line in enumerate(lines[start:start+rows],start):
            self.put(3+n-start,line,curses.A_REVERSE if n==self.pos else 0)
        if not lines: self.put(3,'暂无工作副本')
        hint=HINTS[self.fields()[self.pos]] if self.page else self.project_hint()
        self.put(height-4,hint,self.title)
        self.put(height-3,self.message or '↑↓ 或 j/k 选择 · 1–4 切页 · R 刷新 · Q 退出')
        self.put(height-2,('回车 切换   N 改名   D 解绑别名' if not self.page
                          else '回车 编辑   S 保存全部   R 放弃重载'))
        win.refresh()

    def ask(self,prompt):
        self.draw()
        self.put(self.win.getmaxyx()[0]-1,prompt+' [y/N]',curses.A_BOLD)
        self.win.refresh()
        return self.win.get_wch() in ('Y','y')

    def text(self,label,current):
        win=self.win
        index=len(current)
        while True:
            h,w=win.getmaxyx()
            win.erase()
            self.put(0,label,self.title)
            self.put(2,'← → 移动 · Ctrl+U 清空 · 回车 确定 · Esc 取消')
            before=clip(current[:index],max(1,w-10),True)
            self.put(4,('…' if len(before)<index else '')+before+'▏'+current[index:])
            win.refresh()
            key=win.get_wch()
            if key=='\x1b': return None
            if key in ('\n','\r',curses.KEY_ENTER): return current
            if key=='\x15': current,index='',0
            elif key==curses.KEY_LEFT: index=max(0,index-1)
            elif key==curses.KEY_RIGHT: index=min(len(current),index+1)
            elif key==curses.KEY_HOME: index=0
            elif key==curses.KEY_END: index=len(current)
            elif key in ('\b','\x7f',curses.KEY_BACKSPACE) and index:
                current=current[:index-1]+current[index:]
                index-=1
            elif key==curses.KEY_DC: current=current[:index]+current[index+1:]
            elif isinstance(key,str) and key.isprintable() and len(current)<65536:
                current=current[:index]+key+current[index:]
                index+=1

    def project(self,key):
        if not self.items: return
        _,ident,name,_=self.items[self.pos]
        if key in ('n','N'):
            entry=self.text('项目别名 · '+ident,name)
            if entry is None: return
            if not projects.valid(entry): raise ValueError('别名须以文字或数字开头，最多 40 字，不用 project- 前缀')
            args=['name',entry,ident]
        elif key in ('d','D'):
            if not name or not self.ask('仅解绑 '+name+'，保留副本？'): return
            args=['forget',name]
        else: args=['use',ident]
        with contextlib.redirect_stdout(io.StringIO()) as out,contextlib.redirect_stderr(io.StringIO()):
            try: projects.manage(args,self.remember,self.last,expected=self.names)
            except SystemExit: raise ValueError('操作失败，请检查副本、重复别名或按 R 刷新') from None
        self.message=out.getvalue().strip()
        self.refresh()

    def action(self,key):
        self.message=''
        dirty=self.data!=self.original
        if key in ('q','Q','\x1b'):
            return not dirty or self.ask('退出并放弃未保存的配置？')
        if key in ('1','2','3','4','\t'):
            self.page=((self.page+1)%4 if key=='\t' else int(key)-1)
            self.pos=0
        elif key in ('j',curses.KEY_DOWN): self.pos+=1
        elif key in ('k',curses.KEY_UP): self.pos=max(0,self.pos-1)
        elif key in ('r','R'):
            if not dirty or self.ask('放弃更改并重新加载？'):
                self.reload()
                self.message='已刷新'
        elif key in ('s','S') and dirty:
            count=sum(settings.value(self.data,k)!=settings.value(self.original,k) for k in settings.FIELDS)
            if self.ask(f'保存 {count} 项，备份原文件并重建注释？'):
                raw=settings.render(self.data)
                settings.save(self.raw,raw)
                self.raw,self.original=raw,self.data
                self.message='配置已备份并保存 · 新会话生效'
        elif not self.page and key in ('n','N','d','D','\n','\r',curses.KEY_ENTER):
            self.project(key)
        elif self.page and key in ('\n','\r',curses.KEY_ENTER):
            field=self.fields()[self.pos]
            new=self.text(field+' · '+HINTS[field],display(settings.value(self.data,field)))
            if new is not None: self.data=settings.changed(self.data,field,new)
        return False

    def run(self,win):
        self.win=win
        self.title=curses.A_BOLD
        curses.set_escdelay(40)
        with contextlib.suppress(curses.error):
            curses.curs_set(0)
            if curses.has_colors():
                curses.use_default_colors()
                curses.init_pair(1,curses.COLOR_CYAN,-1)
                self.title|=curses.color_pair(1)
        while True:
            self.draw()
            try:
                if self.action(win.get_wch()): break
            except ValueError as e: self.message=str(e)
            except OSError: self.message='读写失败，请检查文件权限'


def manage(argv,remember,last):
    parser=argparse.ArgumentParser(prog='pirten-native manage',description='在本地管理项目与网络、资源、预算。不启动任务。')
    parser.parse_args(argv)
    if not sys.stdin.isatty() or not sys.stdout.isatty() or os.getenv('TERM','dumb')=='dumb':
        parser.error('需要交互式终端，也可使用 projects 或 config 子命令')
    os.umask(0o077)
    try:
        manager=Manager(remember,last)
        curses.wrapper(manager.run)
    except (OSError,curses.error,ValueError): parser.error('请检查终端、项目目录和默认配置')
