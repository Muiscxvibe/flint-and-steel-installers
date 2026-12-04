#!/usr/bin/env python3
"""Install a Flint and Steel release on your PS4 using GoldHEN FTP."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
import ftplib
import hashlib
import http.client
import io
import ipaddress
import json
from pathlib import Path
import re
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import urllib.error
import urllib.request
from uuid import uuid4


ROOT = Path(__file__).resolve().parent
GOLDHEN = '/data/GoldHEN'
PLUGIN_DIR = f'{GOLDHEN}/plugins'
INI = f'{GOLDHEN}/plugins.ini'
TITLE = 'CUSA00265'
FTP_PORT = 2121
SERVER = '185.36.205.4'
SERVER_PORT = 7865
SERVER_LIST = (('EU LCE', ''), ('EU LCE Battle', '|mg=1'),
               ('EU LCE Tumble', '|mg=2'), ('EU LCE Glide', '|mg=3'))
SERVERS = '/data/lce-servers.conf'
ACCOUNT = '/data/lce-account.conf'
CA = '/data/lce-account-ca.pem'
CA_SHA256 = '1cad03f676b9f0fbc31aba791a691d1f1502ffb9308298f7f141aca36ff68970'
LEGACY_PRX = re.compile(r'(?:lce_superplugin|mc195_lce_session)(?:[_-][a-z0-9-]+)?\.prx$', re.I)
PLUGIN_REPO = 'Muiscxvibe/lce-ps4-superplugin'
MANIFEST_URL = f'https://raw.githubusercontent.com/{PLUGIN_REPO}/main/official-builds.json'
RELEASES = f'https://github.com/{PLUGIN_REPO}/releases/download'
USER_AGENT = 'flint-and-steel-installer'
MAX_PRX = 64 * 1024 * 1024
BUILD_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,99}')
SHA256 = re.compile(r'[0-9a-f]{64}')


def local_ip():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route:
        route.connect((SERVER, SERVER_PORT))
        address = ipaddress.IPv4Address(route.getsockname()[0])
    if not any(address in ipaddress.ip_network(net) for net in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')):
        raise RuntimeError('No private IPv4 route found. Connect to the same home network as your PS4.')
    return address


def open_ftp(host, timeout):
    ftp = ftplib.FTP(timeout=timeout)
    try:
        ftp.connect(str(host), FTP_PORT)
        if not re.search(r'PS4|GoldHEN', ftp.getwelcome(), re.I):
            raise RuntimeError('The FTP server did not identify itself as GoldHEN or PS4 FTP.')
        ftp.login()
        return ftp
    except BaseException:
        ftp.close()
        raise


def probe(host):
    try:
        with open_ftp(host, 0.7) as ftp:
            ftp.cwd('/data')
        return host
    except (OSError, EOFError, RuntimeError, ftplib.Error):
        return None


def find_console():
    address = local_ip()
    network = ipaddress.ip_network(f'{address}/24', strict=False)
    print('Looking for GoldHEN FTP on your local network…', flush=True)
    with ThreadPoolExecutor(max_workers=40) as executor:
        found = [host for host in executor.map(probe, (host for host in network.hosts() if host != address)) if host]
    if len(found) != 1:
        raise RuntimeError('Enable GoldHEN FTP on your PS4 and keep only that PS4’s FTP server on, then retry.'
                           if found else 'PS4 not found. Enable GoldHEN FTP and put both devices on the same network. Try again with your VPN off.')
    return found[0]


def verified_file(path, expected_hash):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected_hash:
        raise RuntimeError(f'Checksum failed for {path.name}. Extract a fresh copy of the release ZIP.')
    return data


class NotFound(Exception):
    """The URL answered 404: the file is not public (yet)."""


def fetch(url, limit, timeout=60):
    request = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = response.read(limit + 1)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise NotFound(url) from None
        raise RuntimeError(f'GitHub answered HTTP {exc.code} for {url}. Try again later.') from None
    except urllib.error.URLError as exc:
        # python.org builds on macOS can lack a CA bundle; the system curl has one.
        if not isinstance(exc.reason, ssl.SSLCertVerificationError) or not shutil.which('curl'):
            raise
        data = fetch_with_curl(url, limit, timeout)
    if len(data) > limit:
        raise RuntimeError(f'Download from {url} is larger than expected.')
    return data


def fetch_with_curl(url, limit, timeout):
    result = subprocess.run(['curl', '-fsSL', '--proto', '=https', '--max-time', str(timeout),
                             '--max-filesize', str(limit), '-A', USER_AGENT, '-w', '\n%{http_code}', url],
                            capture_output=True, check=False)
    body, _, code = result.stdout.rpartition(b'\n')
    if code.strip() == b'404':
        raise NotFound(url)
    if result.returncode:
        raise OSError(f'download failed for {url}')
    return body


def official_build():
    try:
        manifest = json.loads(fetch(MANIFEST_URL, 1024 * 1024).decode('utf-8'))
        build = manifest['current']
        digest = manifest['builds'][build]['prx_sha256']
    except NotFound:
        raise RuntimeError('The official build list is missing from GitHub. Try again later.') from None
    except (UnicodeDecodeError, ValueError, KeyError, TypeError):
        raise RuntimeError('The official build list on GitHub could not be read. Try again later.') from None
    if not isinstance(build, str) or not BUILD_ID.fullmatch(build) \
            or not isinstance(digest, str) or not SHA256.fullmatch(digest):
        raise RuntimeError('The official build list on GitHub could not be read. Try again later.')
    return build, digest


def plugin_urls(build):
    yield f'{RELEASES}/{build}/mc195_lce_session_{build}.prx'
    version = re.search(r'[0-9]{14}$', build)
    if version:
        yield f'{RELEASES}/session-plugin-v{version.group()}/mc195_lce_session.prx'


def download_plugin(build, digest):
    for url in plugin_urls(build):
        try:
            data = fetch(url, MAX_PRX)
        except NotFound:
            continue
        if hashlib.sha256(data).hexdigest() != digest:
            raise RuntimeError(f'The download of {build} failed its SHA-256 check. Nothing was installed. Try again.')
        return data
    raise RuntimeError(f'The current official build {build} is not available for public download yet. '
                       'Nothing was installed. Try again later.')


def local_plugin(path, build, digest):
    data = Path(path).read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise RuntimeError(f'{Path(path).name} is not the current official build {build} '
                           f'(expected SHA-256 {digest}). Nothing was installed.')
    return data


def current_plugin(path=None):
    """Return (build, sha256, prx bytes) for the current official build. Never falls back to an older build."""
    print('Checking GitHub for the current official plugin build…', flush=True)
    offline = ('Could not reach GitHub to get the current official plugin. '
               'Connect this computer to the internet and retry. Nothing was installed.')
    try:
        build, digest = official_build()
    except (OSError, EOFError, http.client.HTTPException):
        raise RuntimeError(offline) from None
    if path:
        return build, digest, local_plugin(path, build, digest)
    try:
        return build, digest, download_plugin(build, digest)
    except (OSError, EOFError, http.client.HTTPException):
        raise RuntimeError(offline) from None


def get(ftp, path):
    buf = io.BytesIO()
    try:
        ftp.retrbinary(f'RETR {path}', buf.write)
    except ftplib.error_perm as exc:
        # A 550 alone can mean permission denied. Check the directory before creating a file.
        if not str(exc).startswith('550') or listed_size(ftp, path) is not None:
            raise
        return None
    return buf.getvalue()


def put(ftp, path, data):
    ftp.storbinary(f'STOR {path}', io.BytesIO(data))


def listed_size(ftp, path):
    parent, name = path.rsplit('/', 1)
    lines = []
    ftp.retrlines(f'LIST {parent}', lines.append)
    for line in lines:
        fields = line.split(maxsplit=8)
        if len(fields) == 9 and fields[8].rsplit('/', 1)[-1] == name:
            return int(fields[4])
    return None


def replace(ftp, path, data, suffix, *, binary=False):
    pending = f'{path}.flint-{suffix}.tmp'
    try:
        put(ftp, pending, data)
        # PS4 FTP can transform PRX data on RETR. Check the stored size for plugins.
        staged_ok = listed_size(ftp, pending) == len(data) if binary else get(ftp, pending) == data
        if not staged_ok:
            raise RuntimeError(f'Upload verification failed for {path}.')
        ftp.rename(pending, path)
        saved_ok = listed_size(ftp, path) == len(data) if binary else get(ftp, path) == data
        if not saved_ok:
            raise RuntimeError(f'Saved file verification failed for {path}.')
    finally:
        with suppress(ftplib.Error, OSError, EOFError):
            ftp.delete(pending)


def with_plugin(text, target):
    lines = []
    in_title = False
    seen_title = False
    for line in text.splitlines():
        item = line.strip()
        if item.startswith('[') and item.endswith(']'):
            in_title = item.upper() == f'[{TITLE}]'
            lines.append(line)
            if in_title and not seen_title:
                lines.append(f'{target}=true')
                seen_title = True
            continue
        entry, sep, _ = item.partition('=')
        entry = entry.strip()
        if in_title and sep and entry.startswith('/') and LEGACY_PRX.fullmatch(entry.rsplit('/', 1)[-1]):
            if entry != target:
                lines.append(f'{entry}=false')
            continue
        lines.append(line)
    if not seen_title:
        if lines:
            lines.append('')
        lines.extend((f'[{TITLE}]', f'{target}=true'))
    return '\n'.join(lines) + '\n'


def install(ftp, digest, plugin, ca):
    suffix = uuid4().hex[:12]
    target = f'{PLUGIN_DIR}/mc195_lce_session_{digest[:16]}.prx'
    for folder in (GOLDHEN, PLUGIN_DIR):
        with suppress(ftplib.error_perm):
            ftp.mkd(folder)
        ftp.cwd(folder)

    paths = [CA, SERVERS, ACCOUNT, INI]
    old = {path: get(ftp, path) for path in paths}
    ini = (old[INI] or b'').decode('utf-8-sig')
    lines = (old[ACCOUNT] or b'').decode('utf-8-sig').splitlines()
    identity = lines[3].strip() if len(lines) > 3 else ''
    if not re.fullmatch(r'[0-9a-f]{64}', identity):
        identity = secrets.token_hex(32)
    new = {INI: with_plugin(ini, target).encode(), CA: ca,
           SERVERS: ''.join(f'{name}|{SERVER}|{SERVER_PORT}{route}\n'
                            for name, route in SERVER_LIST).encode(),
           ACCOUNT: f'{SERVER}\n{SERVER_PORT}\nhttps://{SERVER}:{SERVER_PORT}/v1/auth\n{identity}\n'.encode()}

    changed = [path for path in paths if new[path] != old[path]]
    print('Uploading the verified plugin…', flush=True)
    replace(ftp, target, plugin, suffix, binary=True)
    for path in changed:
        if old[path] is not None:
            replace(ftp, f'{path}.bak-{suffix}', old[path], suffix)

    attempted = []
    try:
        for path in changed:
            attempted.append(path)
            replace(ftp, path, new[path], suffix)
    except (OSError, EOFError, RuntimeError, ftplib.Error):
        for path in reversed(attempted):
            try:
                if old[path] is not None:
                    replace(ftp, path, old[path], suffix)
                elif get(ftp, path) is not None:
                    ftp.delete(path)
            except (OSError, EOFError, RuntimeError, ftplib.Error):
                print(f'Restore failed for {path}. Backup suffix: .bak-{suffix}', file=sys.stderr)
        raise
    return suffix if changed else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dry-run', action='store_true',
                        help='download and verify the current official plugin without contacting the PS4')
    parser.add_argument('--file', metavar='PRX',
                        help='use a PRX you downloaded yourself; it must match the current official SHA-256')
    args = parser.parse_args()
    ca = verified_file(ROOT / 'lce-account-ca.pem', CA_SHA256)
    build, digest, plugin = current_plugin(args.file)
    print(f'Verified official build {build} (SHA-256 {digest}).')
    if args.dry_run:
        return
    if input('Close Minecraft on the PS4. Is it closed? [y/N] ').strip().lower() not in ('y', 'yes'):
        raise RuntimeError('Close Minecraft and run the installer again.')
    with open_ftp(find_console(), 35) as ftp:
        backup = install(ftp, digest, plugin, ca)
    if backup:
        print(f'Configuration backup suffix: .bak-{backup}')
    print('Done. Start Minecraft and choose Update Later if prompted.')
    print('Find EU LCE and its minigames under Play Game → Join.')


if __name__ == '__main__':
    try:
        main()
    except (OSError, EOFError, ValueError, RuntimeError, ftplib.Error) as exc:
        sys.exit(f'Install stopped: {exc}')
