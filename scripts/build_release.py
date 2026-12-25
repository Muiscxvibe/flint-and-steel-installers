#!/usr/bin/env python3
"""Build dist/Flint-and-Steel-Online-Installer.zip (no bundled plugin) and dist/SHA256SUMS.txt.

The installers download the current official plugin at run time, so the ZIP only
carries launchers, installer sources, the public server CA and the README.
Output is reproducible: fixed timestamps, sorted entries, fixed permissions.
"""

import hashlib
from pathlib import Path
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / 'dist'
NAME = 'Flint-and-Steel-Online-Installer.zip'
FOLDER = 'Flint and Steel Online Installer'
FILES = {
    'Install Plugin (Linux).sh': 0o755,
    'Install Plugin (macOS).command': 0o755,
    'Install Plugin (Windows).bat': 0o644,
    'README.md': 0o644,
    'install_plugin.ps1': 0o644,
    'install_plugin.py': 0o755,
    'lce-account-ca.pem': 0o644,
    'ps5-loader/LICENSE': 0o644,
    'ps5-loader/Makefile': 0o644,
    'ps5-loader/README.md': 0o644,
    'ps5-loader/main.c': 0o644,
    'ps5-loader/ps4plugins.elf': 0o644,
    'ps5-loader/pt.c': 0o644,
    'ps5-loader/pt.h': 0o644,
}
STAMP = (2026, 1, 1, 0, 0, 0)


def main():
    subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests', '-q'], cwd=ROOT, check=True)
    bat = (ROOT / 'Install Plugin (Windows).bat').read_bytes()
    if b'\r\n' not in bat or bat.replace(b'\r\n', b'').count(b'\n'):
        sys.exit('Install Plugin (Windows).bat must use CRLF line endings.')
    DIST.mkdir(exist_ok=True)
    target = DIST / NAME
    with zipfile.ZipFile(target, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name in sorted(FILES):
            info = zipfile.ZipInfo(f'{FOLDER}/{name}', STAMP)
            info.create_system = 3
            info.external_attr = (0o100000 | FILES[name]) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, (ROOT / name).read_bytes())
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    (DIST / 'SHA256SUMS.txt').write_text(f'{digest}  {NAME}\n')
    print(f'{target}\n{digest}')


if __name__ == '__main__':
    main()
