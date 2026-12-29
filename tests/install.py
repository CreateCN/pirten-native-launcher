"""End-to-end user installation and removal. Only operates under temporary HOME."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root/'src'))
from pirten_native import cli, installer, toolchain, settings


def exercise(opts):
    distribution=root/'dist/pirten-native'
    with tempfile.TemporaryDirectory() as folder:
        home=Path(folder)
        entry=home/'.local/bin/pirten-native'
        entry.parent.mkdir(parents=True,mode=0o700)
        (entry.parent/'codex').symlink_to(cli.binary())
        config=home/'.config/pirten-native/network.toml'
        data=home/'.local/share/pirten-native'
        base=home/'PirtenCopies'
        env=dict(HOME=folder,PATH='/usr/local/bin:/usr/bin:/bin',LANG='C.UTF-8')
        def invoke(*args,fail=False):
            p=subprocess.run(args,cwd=home,env=env,stdin=subprocess.DEVNULL,capture_output=True,timeout=160)
            assert (p.returncode==0)!=fail,(args,p.returncode,p.stderr[-210:],p.stdout[-160:])
            return p.stdout.decode()
        rust=[]
        if opts.rust_debs:
            rust=['--rust-debs',str(opts.rust_debs.resolve())]
        else:
            data.mkdir(parents=True,mode=0o700)
            shutil.copytree(toolchain.validate(),data/toolchain.RUST)
        entry.write_bytes(b'not managed')
        entry.chmod(0o700)
        invoke(distribution,'install','--replace',*rust,fail=True)
        assert entry.read_bytes()==b'not managed'
        entry.unlink()
        if opts.legacy:
            assert hashlib.sha256(opts.legacy.read_bytes()).hexdigest() in installer.LEGACY
            shutil.copyfile(opts.legacy,entry)
            entry.chmod(0o700)
            config.parent.mkdir(parents=True,mode=0o700,exist_ok=True)
            old=b'groups=["npm","rust"]\ndomains=["docs.rs"]\n[proxy]\nmode="auto"\nremote_dns=true\n'
            settings.write(config,old)
            invoke(distribution,'install',*rust,fail=True)
            invoke(distribution,'install','--replace',*rust)
            assert settings.parse(config.read_bytes())==(settings.parse(old)[0],1)
            assert next((config.parent/'backups').iterdir()).read_bytes()==old
            assert '0.4.0' in invoke(entry,'rollback')
            assert config.read_bytes()==old and entry.read_bytes()==opts.legacy.read_bytes()
            invoke(distribution,'install','--replace',*rust)
            print('PASS legacy upgrade, matching rollback, upgrade again',flush=True)
        else:
            invoke(distribution,'install',*rust)
        assert config.stat().st_mode&0o777==0o600
        assert entry.read_bytes()==distribution.read_bytes()
        assert entry.stat().st_mode&0o777==0o700
        assert 'SHA-256' in invoke(entry,'verify')
        assert '配置有效' in invoke(entry,'config','validate')
        work=base/'project-12345678'
        work.mkdir(mode=0o700)
        (work/'data').write_bytes(b'keep')
        invoke(entry,'config','set','budget.max_requests','330')
        invoke(entry,'projects','name','demo',work.name)
        invoke(entry,'projects','use','demo')
        keep=config.read_bytes()
        invoke(distribution,'install',*rust)
        assert keep==config.read_bytes()
        assert 'demo' in invoke(entry,'projects','list')
        if opts.check:
            assert '工具检查通过' in invoke(entry,'--check')
            print('PASS actual installed bwrap, Codex and Rust tools',flush=True)
        invoke(entry,'uninstall')
        assert entry.exists()
        invoke(entry,'uninstall','--yes')
        assert not entry.exists()
        assert keep==config.read_bytes() and (work/'data').read_bytes()==b'keep'
        invoke(distribution,'install',*rust)
        assert 'demo' in invoke(entry,'projects','list')
        assert keep==config.read_bytes()
        assert 'SHA-256' in invoke(entry,'verify')
        item=data/toolchain.RUST/'cargo-fmt'
        item.chmod(0o700)
        item.write_bytes(b'changed')
        invoke(entry,'verify',fail=True)
        print('PASS install, verify, repeat, uninstall, reinstall, refusal of unknown files and modified tools')


parser=argparse.ArgumentParser()
parser.add_argument('--rust-debs',type=Path)
parser.add_argument('--check',action='store_true')
parser.add_argument('--legacy',type=Path)
exercise(parser.parse_args())
