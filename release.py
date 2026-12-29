"""Build a local review archive. Never sign, fetch or upload a release."""
import argparse
import hashlib
from pathlib import Path
import os
import re
import runpy
import tempfile
import tomllib
import zipfile

ROOT = Path(__file__).resolve().parent
DOCS = (
    'README.md', 'CHANGELOG.md', 'SECURITY.md', 'ROADMAP.md',
    'docs/USER-GUIDE.zh-CN.md', 'docs/RELEASE-VERIFICATION.zh-CN.md',
    'docs/V1.1-VERIFICATION.zh-CN.md',
    'LICENSE',
)
# Deliberately enumerate every file. Test probes, local settings and extra .py
# files must not enter either the review package or the embedded executable.
MODULES = (
    '__init__ background checkpoint cli delivery inner installer lifecycle manager '
    'meter projects quota resilience reviewers runtime session settings toolchain '
    'tui updates workspace'
).split()
TESTS = (
    'install interactive isolated manage programming quota_volume release sandbox '
    'service terminal test_background test_build test_checkpoint test_delivery '
    'test_lifecycle test_loop test_manager test_meter test_network test_projects '
    'test_quota test_resilience test_reviewers test_settings test_toolchain test_tui test_cli_options '
    'test_updates test_workspace'
).split()
SOURCES = (
    'build.py', 'pyproject.toml', 'release.py', 'src/__main__.py', 'tests/mock.txt',
    *(f'src/pirten_native/{name}.py' for name in MODULES),
    *(f'tests/{name}.py' for name in TESTS),
)


def content(root, name):
    path = root / name
    if path.resolve() != path or not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError(f'Expected a standalone release file: {name}')
    return path.read_bytes()


def checksum(name, data):
    return f'{hashlib.sha256(data).hexdigest()}  {name}\n'.encode('ascii')


def package(root, destination):
    """Stage the exact allowlist first, then build the zipapp from that stage."""
    root = root.resolve()
    docs = root.parent if root.name == 'source' and not (root / 'README.md').exists() else root
    parts = {name: content(docs, name) for name in DOCS}
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp)
        for name in SOURCES:
            raw = content(root, name)
            parts['source/' + name] = raw
            target = stage / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)
        version = tomllib.loads(parts['source/pyproject.toml'].decode())['project']['version']
        if not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', version):
            raise ValueError('Invalid release version')
        stem = 'Pirten-Native-' + version
        app = stage / 'pirten-native'
        runpy.run_path(str(stage / 'build.py'))['build'](stage, app)
        parts['pirten-native'] = app.read_bytes()
    parts['SHA256SUMS'] = b''.join(checksum(name, parts[name]) for name in sorted(parts))

    # Require a fresh directory. Existing drafts, user files and releases stay intact.
    destination.mkdir(mode=0o700)
    archive = destination / (stem + '.zip')
    with archive.open('xb') as stream:
        os.fchmod(stream.fileno(), 0o600)
        with zipfile.ZipFile(stream, 'w') as output:
            for name, data in sorted(parts.items()):
                info = zipfile.ZipInfo(stem + '/' + name, (2020, 1, 1, 0, 0, 0))
                info.create_system = 3
                info.external_attr = (0o100700 if name == 'pirten-native' else 0o100600) << 16
                output.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    with archive.with_suffix('.zip.sha256').open('xb') as sidecar:
        os.fchmod(sidecar.fileno(), 0o600)
        sidecar.write(checksum(archive.name, archive.read_bytes()))
    return archive


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Build the local review ZIP and SHA-256 sidecar.')
    parser.add_argument('destination', type=Path, help='A new, unused output directory')
    print(package(ROOT, parser.parse_args().destination))
