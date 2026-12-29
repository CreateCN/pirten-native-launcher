"""User-scoped Rust helpers, pinned to the Ubuntu resolute amd64 package contents."""
import os
from pathlib import Path
import stat
import subprocess
import tempfile

from . import lifecycle as lc, settings

RUST='rust-1.93.1-ubuntu6'
PACKAGES={
    'rustfmt-1.93_1.93.1+dfsg-0ubuntu6_amd64.deb':'5637586a3abb61497418e14b076d75ed9d127cfc0f29f690beb6a304fb684abd',
    'rust-1.93-clippy_1.93.1+dfsg-0ubuntu6_amd64.deb':'1af7f95f039fbe7c12b64240662df45814dc0e96d3148b18881b6032d79c6142',
}
TOOLS={
    'cargo-clippy':'3b6c8a2e2286f9bc33809bcf17ca138df8b9a4acc69ddab2adf8fce1d3c1441a',
    'cargo-fmt':'4030465d57d7dbd7314f01e3aa16120946fa55848589697cc82967a550a5e001',
    'clippy-driver':'1c536faef205aad79bdd71e96cbb18450f682c037828dd364a63e324e7227888',
    'rustfmt':'9466e30802f95e439228234c8cadb7b537416095cf1ee1370d021c15ea69496b',
    'copyright':'365da590d0bf0cdfa9b5e2e52b7d3f0e1d5d3945ada234b048337b778fd33adf',
}


def content(path,expected):
    try:
        with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),'rb') as file:
            st=os.fstat(file.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_size>16*1024**2: raise ValueError
            blob=file.read(16*1024**2+1)
            if lc.digest(blob)!=expected: raise ValueError
            return blob
    except (OSError,ValueError):
        raise lc.MaintenanceError('Rust 工具缺失或校验失败，请核对固定版本的软件包') from None


def validate():
    root=lc.data()/RUST
    if not root.is_dir() or root.resolve()!=root or root.stat().st_uid!=os.getuid() or root.stat().st_mode&0o077:
        raise lc.MaintenanceError('Rust 工具目录权限异常或未安装')
    for name,expected in TOOLS.items():
        path=root/name
        content(path,expected)
        meta=path.lstat()
        if (meta.st_uid!=os.getuid() or meta.st_nlink!=1 or meta.st_mode&0o077 or
                (name!='copyright' and not os.access(path,os.X_OK))):
            raise lc.MaintenanceError('Rust 工具文件归属、链接或权限异常')
    return root


def install(debs=None):
    target=lc.data()/RUST
    if os.path.lexists(target): return validate()
    with tempfile.TemporaryDirectory(dir=lc.data()) as tmp:
        folder=Path(tmp)
        source=Path('/')
        if debs:
            source=folder/'extracted'
            for name,expected in PACKAGES.items():
                # Extract precisely the bytes verified above, with no maintainer scripts.
                package=folder/name
                settings.write(package,content(debs/name,expected))
                subprocess.run(['/usr/bin/dpkg-deb','--extract',package,source],check=True,timeout=30,
                               cwd=folder,env={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8'},
                               stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        output=folder/'checked'
        output.mkdir(mode=0o700)
        for name,expected in TOOLS.items():
            file=(source/'usr/share/doc/rustfmt-1.93/copyright' if name=='copyright'
                  else source/'usr/lib/rust-1.93/bin'/name)
            settings.write(output/name,content(file,expected),0o400 if name=='copyright' else 0o500)
        output.rename(target)
    return validate()
