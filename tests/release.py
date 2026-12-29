"""Exercise the review archive with a fresh extraction and no access to a live API."""
import hashlib
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
release = runpy.run_path(str(ROOT / 'release.py'))


def run():
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder)
        first = release['package'](ROOT, work / 'first')
        try:
            release['package'](ROOT, first.parent)
        except FileExistsError:
            pass
        else:
            raise AssertionError('Existing releases must never be replaced')
        assert first.stat().st_mode & 0o777 == 0o600
        assert first.with_suffix('.zip.sha256').read_bytes() == release['checksum'](first.name, first.read_bytes())
        home = work / 'home'
        home.mkdir(mode=0o700)
        env = dict(HOME=str(home), PATH='/usr/bin:/bin', LANG='C.UTF-8')

        def execute(*args, cwd=work):
            return subprocess.check_output(args, cwd=cwd, env=env, timeout=30, stdin=subprocess.DEVNULL)

        with zipfile.ZipFile(first) as archive:
            expected = {*release['DOCS'], 'pirten-native', 'SHA256SUMS'}
            expected.update('source/' + path for path in release['SOURCES'])
            assert 'LICENSE' in expected
            assert 'EMAIL-DRAFT.zh-CN.md' not in expected
            assert archive.read(first.stem + '/LICENSE').startswith(b'MIT License')
            assert archive.testzip() is None
            assert archive.namelist() == [first.stem + '/' + path for path in sorted(expected)]
            for item in archive.infolist():
                mode = 0o100700 if item.filename == first.stem + '/pirten-native' else 0o100600
                assert item.external_attr >> 16 == mode
        execute('unzip', '-q', first)
        root = work / first.stem
        source = root / 'source'
        execute('sha256sum', '-c', first.name + '.sha256', cwd=first.parent)
        assert execute('sha256sum', '-c', 'SHA256SUMS', cwd=root).count(b': OK') == len(expected) - 1
        assert execute(root / 'pirten-native', '--version').strip() == first.stem.replace('-', ' ').encode()
        execute(sys.executable, '-I', 'build.py', cwd=source)
        assert (root / 'pirten-native').read_bytes() == (source / 'dist/pirten-native').read_bytes()

        # Probes and private settings in the developer checkout must be excluded
        # even if they would normally be matched by a recursive Python glob.
        (source / 'src/pirten_native/experimental.py').write_text('raise Exception()')
        (source / 'tests/probe.py').write_text('do not bundle')
        (root / 'network.toml').write_text('local settings')
        execute(sys.executable, '-I', 'release.py', work / 'second', cwd=source)
        assert (work / 'second' / first.name).read_bytes() == first.read_bytes()
        original = source / 'tests/mock.txt'
        original.rename(source / 'saved')
        original.symlink_to('../saved')
        try:
            release['package'](source, work / 'third')
        except ValueError:
            pass
        else:
            raise AssertionError('Links must not enter the package')
        print('PASS archive checksums, file selection, modes, exact rebuild and overwrite refusal')
        print('SHA-256', hashlib.sha256(first.read_bytes()).hexdigest())


if __name__ == '__main__':
    run()
