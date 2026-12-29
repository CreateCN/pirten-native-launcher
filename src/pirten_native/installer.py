"""Explicit, per-user installation of the local release. No downloads or root operations."""
import argparse
import os
from pathlib import Path
import platform
import subprocess
import sys

from . import VERSION, lifecycle as lc, projects, settings, toolchain

# The only legacy installer directly supported here is the verified local 0.4.0 zipapp.
LEGACY={'faeb685757ff8f0a124e4f12c18c93ca0242a29ca0d464b58ada975cc39d251d':'0.4.0'}


def dependencies(binary):
    if platform.machine()!='x86_64' or not sys.platform.startswith('linux') or sys.version_info[:2]!=(3,14):
        raise lc.MaintenanceError('此构建面向 Ubuntu 26.04 amd64 和系统 Python 3.14')
    for asset in ('/usr/bin/bwrap','/usr/bin/git','/usr/bin/systemd-run','/usr/bin/cargo','/usr/bin/rustc',
                  '/usr/local/bin/node','/usr/local/lib/node_modules/npm/bin/npm-cli.js','/usr/bin/gcc',
                  '/usr/lib/rust-1.93','/etc/ssl/certs/ca-certificates.crt','/snap/go/current/bin/go'):
        if not Path(asset).exists(): raise lc.MaintenanceError('缺少宿主依赖 '+asset)
    if binary().is_relative_to(Path.home().resolve()/'PirtenCopies'):
        raise lc.MaintenanceError('不得使用工作副本中的 Codex')
    try:
        import cryptography
        from urllib3.util.ssltransport import SSLTransport
        import websockets
        if websockets.__version__.split('.')[0]!='15': raise ImportError
    except ImportError:
        raise lc.MaintenanceError('请检查系统 Python 的 cryptography、urllib3 和 websockets 15') from None


def load_managed(blob,marker):
    if marker:
        if lc.check_pair(marker.get('current'))['app']!=lc.digest(blob):
            raise lc.MaintenanceError('入口与安装记录不一致，已拒绝替换')
        lc.version(marker.get('version'))
        return marker['version']
    older=LEGACY.get(lc.digest(blob))
    if not older: raise lc.MaintenanceError('现有同名文件不属于已知安装，已保留')
    return older


def install(argv,binary):
    parser=argparse.ArgumentParser(prog='./pirten-native install',
                                   description='安装当前已核验的本地 zipapp。在操作前核实发行来源和校验和。')
    parser.add_argument('--replace',action='store_true',help='升级已识别的旧版本，保存程序和配置备份')
    parser.add_argument('--rust-debs',type=Path,help='固定版本的 Ubuntu rustfmt 和 Clippy 两个 deb 所在目录')
    opts=parser.parse_args(argv)
    source=Path(sys.argv[0]).absolute()
    if source==lc.target(): parser.error('请从解压后的发行目录安装。已安装入口可用 verify 自检')
    if source.resolve()!=source or source.is_relative_to(Path.home().resolve()/'PirtenCopies'):
        parser.error('安装源须为可信发行目录内的独立文件，不接受链接或工作副本')
    dependencies(binary)
    app=lc.safe(source,lc.MAX_APP)
    with lc.lock(True):
        lc.target().parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        lc.check_bin()
        root=Path.home().resolve()/'PirtenCopies'
        settings.private(root)
        if not projects.private(root): raise lc.MaintenanceError('副本目录异常')
        marker=lc.store()/'installed.json'
        with settings.lock(): lc.recover()
        previous=lc.record(marker,{})
        old=lc.safe(lc.target(),lc.MAX_APP) if os.path.lexists(lc.target()) else None
        if old is not None and old!=app:
            if not opts.replace: parser.error('已有安装，升级须显式指定 --replace')
            version=load_managed(old,previous)
            if lc.version(version)>=lc.version(VERSION):
                parser.error('禁止同版本替换或降级。恢复上一版请使用 rollback')
        elif old is not None and previous:
            load_managed(old,previous)
        raw=None
        if os.path.lexists(settings.location()): _,raw=settings.load()
        if old is not None and raw is None:
            raise lc.MaintenanceError('已有安装缺少配置，请先恢复 network.toml')
        cfg=settings.migrate(raw) if raw is not None else settings.render(settings.parse(settings.TEMPLATE.encode())[0])
        lc.health(app,cfg,VERSION)
        try: toolchain.install(opts.rust_debs)
        except subprocess.SubprocessError: raise lc.MaintenanceError('Ubuntu 工具包解包失败') from None
        if old is not None and old!=app:
            lc.switch(app,cfg,VERSION,old,raw)
            print('升级完成，已备份上一版本和配置。可运行 pirten-native rollback')
        else:
            if raw is None: settings.initialize()
            elif cfg!=raw: settings.save(raw,cfg)
            if old is None:
                if os.path.lexists(lc.target()): raise lc.MaintenanceError('安装路径已被占用')
                settings.write(lc.target(),app,0o700)
            if not previous or previous.get('current',{}).get('app')!=lc.digest(app):
                lc.put(marker,dict(version=VERSION,current=lc.pair(app,cfg),previous=None))
            print('已安装，保留原有项目和设置' if old is None else '已是相同版本，未覆盖入口')
        print('Pirten Native',VERSION,lc.target())
        print('请运行 pirten-native --check 验证隔离。不会自动读取密钥或启动任务。')


def verify(argv,binary):
    parser=argparse.ArgumentParser(prog='pirten-native verify',description='核对安装记录、程序摘要、依赖、Rust 工具及配置格式。')
    parser.parse_args(argv)
    if Path(sys.argv[0]).absolute()!=lc.target(): parser.error('请检查已安装的入口')
    lc.check_bin()
    dependencies(binary)
    app=lc.safe(lc.target(),lc.MAX_APP)
    marker=lc.record(lc.store()/'installed.json',{})
    if load_managed(app,marker)!=VERSION: raise lc.MaintenanceError('安装版本不匹配')
    toolchain.validate()
    cfg,_=settings.load()
    print('安装记录、入口、依赖和 Rust 工具已核对 · Pirten Native',VERSION)
    print('入口 SHA-256',lc.digest(app))
    print('当前配置有效，HTTPS 域名',len(settings.allowed(cfg)),'个。配置可独立更改。')


def uninstall(argv):
    parser=argparse.ArgumentParser(prog='pirten-native uninstall',description='仅移除启动入口，保留配置、私有状态、密钥环和工作副本。')
    parser.add_argument('--yes',action='store_true',help='确认备份后移除入口，省略仅预览')
    opts=parser.parse_args(argv)
    if Path(sys.argv[0]).absolute()!=lc.target(): parser.error('请使用已安装的入口')
    lc.check_bin()
    blob=lc.safe(lc.target(),lc.MAX_APP)
    load_managed(blob,lc.record(lc.store()/'installed.json',{}))
    print('仅移除',lc.target(),'· 保留所有副本、配置、工具、备份及密钥环条目')
    if not opts.yes:
        print('预览结束。确认时使用 pirten-native uninstall --yes')
        return
    with settings.lock():
        _,raw=settings.load()
        lc.archive(blob,raw)
        if lc.safe(lc.target(),lc.MAX_APP)!=blob: raise lc.MaintenanceError('卸载时安装入口已变化')
        lc.target().unlink()
    print('入口已移除，程序和配置备份位于',lc.store()/'objects')
