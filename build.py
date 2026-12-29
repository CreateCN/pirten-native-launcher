"""Build a byte-reproducible zipapp from the checked-in Python sources."""
from pathlib import Path
import os
import tempfile
import tomllib
import zipfile

ROOT=Path(__file__).resolve().parent
HEADER=b'#!/usr/bin/python3 -I\n'


def build(root,target):
    src=root/'src'
    version=tomllib.loads((root/'pyproject.toml').read_text())['project']['version']
    files=[src/'__main__.py',*sorted((src/'pirten_native').glob('*.py'))]
    target.parent.mkdir(mode=0o700,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent,delete=False) as out:
        temp=Path(out.name)
        try:
            out.write(HEADER)
            with zipfile.ZipFile(out,'w') as archive:
                for path in files:
                    if path.is_symlink() or not path.is_file(): raise ValueError('Invalid source path')
                    name=path.relative_to(src).as_posix()
                    data=path.read_bytes()
                    if name=='pirten_native/__init__.py' and data.strip()!=f"VERSION='{version}'".encode():
                        raise ValueError('Package and CLI version do not match')
                    compile(data,name,'exec')
                    info=zipfile.ZipInfo(name,date_time=(2020,1,1,0,0,0))
                    info.create_system=3
                    info.external_attr=0o100644 << 16
                    archive.writestr(info,data)
            out.flush()
            os.fchmod(out.fileno(),0o700)
            os.fsync(out.fileno())
            temp.replace(target)
        finally: temp.unlink(missing_ok=True)


if __name__=='__main__':
    build(ROOT,ROOT/'dist/pirten-native')
