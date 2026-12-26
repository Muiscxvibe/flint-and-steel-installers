#!/usr/bin/env python3
"""Install a Flint and Steel release on your PS4 (GoldHEN FTP) or jailbroken PS5 (ftpsrv and ELF loader)."""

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
import time
import urllib.error
import urllib.request
from uuid import uuid4


ROOT = Path(__file__).resolve().parent
VERSION = '1.4.0'
GOLDHEN = '/data/GoldHEN'
PLUGIN_DIR = f'{GOLDHEN}/plugins'
INI = f'{GOLDHEN}/plugins.ini'
TITLE = 'CUSA00265'
FTPSRV_URL = 'https://github.com/ps5-payload-dev/ftpsrv/releases/download/v0.23/ftpsrv-ps5.elf'
FTPSRV_SHA = '93a20d6279e41af4a3d7c5d19edfa7954711a30e6dee921f7a33f3e447ef2ab9'
FTP_PORT = 2121
ELF_PORT = 9021
RETRY_PAUSES = (0, 2, 4)
PS4_BANNER = r'PS4|GoldHEN'
PS5_BANNER = r'ftpsrv'
LOADER = ROOT / 'ps5-loader' / 'ps4plugins.elf'
LOADER_SHA256 = 'ae1f0a6c10e18abe655034c0dd3c5467ae9b522a0c28ff5ca4d3555acc3fdd7a'
LOADER_LOG = '/data/ps5-plugin-port/loader.log'
PLDMGR = '/data/pldmgr'
LOADER_DIR = f'{PLDMGR}/payloads/local/ps4plugins'
AUTOLOAD = f'{PLDMGR}/autoload.txt'
AUTOLOAD_ENTRY = 'local/ps4plugins'
AUTOLOAD_MAX = 4095  # Payload Manager ignores a longer list
SERVER = '185.36.205.4'
SERVER_PORT = 7865
SERVER_LIST = (('EU LCE', ''), ('EU LCE Battle', '|mg=1'),
               ('EU LCE Tumble', '|mg=2'), ('EU LCE Glide', '|mg=3'))
SERVERS = '/data/lce-servers.conf'
ACCOUNT = '/data/lce-account.conf'
CA = '/data/lce-account-ca.pem'
CA_SHA256 = '1cad03f676b9f0fbc31aba791a691d1f1502ffb9308298f7f141aca36ff68970'
LEGACY_PRX = re.compile(r'(?:lce_superplugin|mc195_lce_session|mc195_lce_ps5[a-z0-9]*)(?:[_-][a-z0-9-]+)?\.prx$', re.I)
PLUGIN_REPO = 'Muiscxvibe/lce-ps4-superplugin'
MANIFEST_URL = f'https://raw.githubusercontent.com/{PLUGIN_REPO}/main/official-builds.json'
RELEASES = f'https://github.com/{PLUGIN_REPO}/releases/download'
USER_AGENT = 'flint-and-steel-installer'
MAX_PRX = 64 * 1024 * 1024
BUILD_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,99}')
SHA256 = re.compile(r'[0-9a-f]{64}')
FAILURES = (OSError, EOFError, RuntimeError, ftplib.Error)


def local_ip():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route:
        route.connect((SERVER, SERVER_PORT))
        address = ipaddress.IPv4Address(route.getsockname()[0])
    if not any(address in ipaddress.ip_network(net) for net in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')):
        raise RuntimeError('No private IPv4 route found. Connect to the same home network as your console.')
    return address


def open_ftp(host, timeout, banner=PS4_BANNER):
    ftp = ftplib.FTP(timeout=timeout)
    try:
        ftp.connect(str(host), FTP_PORT)
        if not re.search(banner, ftp.getwelcome(), re.I):
            raise RuntimeError('The FTP server did not identify itself as GoldHEN/PS4 FTP or PS5 ftpsrv.')
        ftp.login()
        return ftp
    except BaseException:
        ftp.close()
        raise


def port_open(host, port, timeout=2):
    try:
        with socket.create_connection((str(host), port), timeout):
            return True
    except OSError:
        return False


def identify(host, timeout):
    """Return (kind, host) of the FTP server on host: PS4, PS5, 'ftpsrv' without an ELF loader, or 'other'. Raises if none answers."""
    with ftplib.FTP(timeout=timeout) as ftp:
        ftp.connect(str(host), FTP_PORT)
        welcome = ftp.getwelcome()
        if re.search(PS4_BANNER, welcome, re.I):
            kind = 'PS4'
        elif re.search(PS5_BANNER, welcome, re.I):
            kind = 'PS5' if port_open(host, ELF_PORT, timeout) else 'ftpsrv'
        else:
            return 'other', host
        ftp.login()
        ftp.cwd('/data')
    return kind, host


def probe(host, timeout=2):
    try:
        found = identify(host, timeout)
    except (OSError, EOFError, ftplib.Error):
        return None
    return None if found[0] == 'other' else found


def wait_for_ftp(host, detected=False, started=False, final=False):
    """A slow network (a phone hotspot) can miss the search. Ask this one address again, patiently."""
    print(f'Waiting for the FTP server at {host}…', flush=True)
    refused = True
    for pause in RETRY_PAUSES:
        time.sleep(pause)
        try:
            kind, _ = identify(host, 10)
        except (OSError, EOFError, ftplib.Error) as exc:
            refused = refused and isinstance(exc, ConnectionRefusedError)
            reason = type(exc).__name__
            continue
        if started and kind != 'PS5':
            raise RuntimeError('Could not verify PS5 ftpsrv after startup. Check the console.')
        if kind == 'other':
            raise RuntimeError(f'The FTP server at {host} is not GoldHEN or ftpsrv. On the PS5, stop the other FTP server, '
                               'start ftpsrv and retry. Nothing was installed.')
        if kind == 'ftpsrv':
            raise RuntimeError(no_loader(host))
        return kind, host
    print(f'{host} does not answer on FTP port {FTP_PORT} ({reason}).')
    if not started and refused and port_open(host, ELF_PORT):
        print('Check Settings > Network > Connection Status > View Connection Status on your PS5.')
        if input(f'Is {host} your PS5? Start ftpsrv for this session? [y/N] ').strip().lower() in ('y', 'yes'):
            try:
                data = fetch(FTPSRV_URL, 1024 * 1024)
            except NotFound:
                raise RuntimeError('Could not download PS5 ftpsrv. Start it manually and retry.') from None
            if hashlib.sha256(data).hexdigest() != FTPSRV_SHA:
                raise RuntimeError('PS5 ftpsrv checksum failed. Nothing sent.')
            if not port_open(host, FTP_PORT):
                print('Starting PS5 ftpsrv...')
                with socket.create_connection((str(host), ELF_PORT), 10) as client:
                    client.sendall(data)
            return wait_for_ftp(host, started=True)
    if (detected or started) and not final:
        print('PS4: enable GoldHEN FTP. PS5: check ftpsrv. On a hotspot, try home Wi-Fi.')
        return ask_address(host, started)
    raise RuntimeError('Check ftpsrv on the PS5 or GoldHEN FTP on PS4. Check that both devices can communicate on the same network.')


def no_loader(host):
    return (f'Found ftpsrv at {host} but no ELF loader on port {ELF_PORT}. '
            'On the PS5, run your jailbreak so the ELF loader is on, then retry. Nothing was installed.')


def ask_address(previous=None, started=False):
    try:
        hint = f'Type R to retry {previous}, ' if previous else 'No console found. '
        text = input(hint + 'type the console IP, or press Enter to stop: ').strip()
        if previous and text.lower() == 'r':
            return wait_for_ftp(previous, started=started, final=True)
    except EOFError:
        text = ''
    if not text:
        raise RuntimeError('No console found. PS4: turn on GoldHEN FTP. PS5: run your jailbreak with its ELF loader '
                           'and start ftpsrv. Keep the console on the same network and try with your VPN off.')
    try:
        host = ipaddress.IPv4Address(text)
    except ValueError:
        host = None
    if host is None or not any(host in ipaddress.ip_network(net) for net in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')):
        raise RuntimeError(f'{text} is not an address on a home network. Nothing was installed.')
    return wait_for_ftp(host, started=started and host == previous, final=True)


def choose(consoles):
    if len(consoles) == 1:
        return consoles[0]
    print('Found more than one console:')
    for number, (kind, host) in enumerate(consoles, 1):
        print(f'  {number}. {kind} at {host}')
    answer = input(f'Install on which one? [1-{len(consoles)}] ').strip()
    if answer not in [str(number) for number in range(1, len(consoles) + 1)]:
        raise RuntimeError('No console chosen. Nothing was installed.')
    return consoles[int(answer) - 1]


def find_console():
    address = local_ip()
    network = ipaddress.ip_network(f'{address}/24', strict=False)
    hosts = [host for host in network.hosts() if host != address]
    print('Looking for your PS4 or PS5 on your local network…', flush=True)
    with ThreadPoolExecutor(max_workers=128) as executor:
        for timeout in (2, 5):
            found = [result for result in executor.map(lambda host: probe(host, timeout), hosts) if result]
            consoles = [(kind, host) for kind, host in found if kind != 'ftpsrv']
            if consoles:
                return choose(consoles)
            loaders = [host for host, is_open in zip(hosts, executor.map(lambda host: port_open(host, ELF_PORT, timeout), hosts))
                       if is_open]
            if loaders or found:
                break
    if loaders:
        _, host = choose([('Possible PS5', h) for h in loaders])
        return wait_for_ftp(host, detected=True)
    if found:
        raise RuntimeError(no_loader(found[0][1]))
    return ask_address()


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


def official_build(console='PS4'):
    try:
        manifest = json.loads(fetch(MANIFEST_URL, 1024 * 1024).decode('utf-8'))
        build = manifest['current'] if console == 'PS4' else manifest.get(f'current_{console.lower()}')
        digest = None if build is None else manifest['builds'][build]['prx_sha256']
    except NotFound:
        raise RuntimeError('The official build list is missing from GitHub. Try again later.') from None
    except (UnicodeDecodeError, ValueError, KeyError, TypeError, AttributeError):
        raise RuntimeError('The official build list on GitHub could not be read. Try again later.') from None
    if build is None:
        raise RuntimeError(f'No official {console} plugin build is published yet. Nothing was installed. '
                           'Try again later.')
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


def current_plugin(path=None, console='PS4'):
    """Return (build, sha256, prx bytes) for the current official build. Never falls back to an older build."""
    print(f'Checking GitHub for the current official {console} plugin build…', flush=True)
    offline = ('Could not reach GitHub to get the current official plugin. '
               'Connect this computer to the internet and retry. Nothing was installed.')
    try:
        build, digest = official_build(console)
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


def remove(ftp, path):
    try:
        ftp.delete(path)
    except ftplib.error_reply as exc:
        # ftplib only knows 250 and 200. ftpsrv up to v0.23 answers "226 File deleted".
        if not str(exc).startswith('2'):
            raise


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
        with suppress(*FAILURES):
            remove(ftp, pending)


def save_all(ftp, reopen, changes, suffix, plugin=None):
    """Write every (path, old, new) in changes after a backup of the old bytes. On a failure, put the old files back.

    plugin is an optional (path, bytes, compare only the size) to write first."""
    backups = [(f'{path}.bak-{suffix}', old) for path, old, _ in changes if old is not None]
    attempted = []
    try:
        if plugin:
            replace(ftp, plugin[0], plugin[1], suffix, binary=plugin[2])
        for path, old in backups:
            replace(ftp, path, old, suffix)
        for path, old, new in changes:
            attempted.append((path, old))
            replace(ftp, path, new, suffix)
    except FAILURES:
        # After a broken transfer this connection can be dead or one reply behind. Use a new one.
        ftp.close()
        try:
            again = reopen()
        except FAILURES:
            again = None
            for path, _ in attempted:
                print(f'Restore failed for {path}. Backup suffix: .bak-{suffix}', file=sys.stderr)
        if again:
            with again:
                put_back(again, attempted, suffix)
                written = [plugin[0]] if plugin else []
                for path in written + [path for path, _ in backups] + [path for path, _, _ in changes]:
                    with suppress(*FAILURES):
                        remove(again, f'{path}.flint-{suffix}.tmp')
        raise


def put_back(ftp, attempted, suffix):
    for path, old in reversed(attempted):
        try:
            if old is not None:
                replace(ftp, path, old, suffix)
            elif get(ftp, path) is not None:
                remove(ftp, path)
        except FAILURES:
            print(f'Restore failed for {path}. Backup suffix: .bak-{suffix}', file=sys.stderr)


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


def install(ftp, reopen, digest, plugin, ca, exact=False):
    """reopen() returns a new connection for the way back after a failure.

    exact: the FTP server returns stored bytes unchanged, so compare the whole plugin, not only its size."""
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
    save_all(ftp, reopen, [(path, old[path], new[path]) for path in changed], suffix, (target, plugin, not exact))
    return suffix if changed else None


def raw_mode(ftp):
    """ftpsrv shows signed PS4 files as decrypted ELF files unless SELF mode is off. SELF toggles it."""
    try:
        if 'disabled' in ftp.sendcmd('SELF') or 'disabled' in ftp.sendcmd('SELF'):
            return
    except ftplib.error_perm:
        pass
    raise RuntimeError('This ftpsrv cannot check uploads (no SELF command). Update ftpsrv on the PS5 and retry. '
                       'Nothing was installed.')


def is_dir(ftp, path):
    try:
        ftp.cwd(path)
        return True
    except ftplib.error_perm:
        return False


def confirm(question, refusal):
    if input(f'{question} [y/N] ').strip().lower() not in ('y', 'yes'):
        raise RuntimeError(refusal)


def install_autoload(ftp, reopen, loader, suffix):
    """Put the loader into Payload Manager and append it to the autoload list. Other lines are kept."""
    old_list = get(ftp, AUTOLOAD)
    listed = old_list or b''
    lines = [line.strip() for line in listed.split(b'\n')]
    present = any(line == AUTOLOAD_ENTRY.encode() or line.endswith(b'ps4plugins.elf') for line in lines)
    separator = b'\n' if listed and not listed.endswith(b'\n') else b''
    updated = listed + separator + AUTOLOAD_ENTRY.encode() + b'\n'
    if not present and len(updated) > AUTOLOAD_MAX:
        raise RuntimeError('The Payload Manager autoload list is full. Remove an entry you do not need and retry.')
    for folder in (f'{PLDMGR}/payloads', f'{PLDMGR}/payloads/local', LOADER_DIR):
        with suppress(ftplib.error_perm):
            ftp.mkd(folder)
    path = f'{LOADER_DIR}/ps4plugins.elf'
    old = get(ftp, path)
    changes = [(path, old, loader)] if old != loader else []
    if not present:
        changes.append((AUTOLOAD, old_list, updated))
    save_all(ftp, reopen, changes, suffix)


def loader_log(ftp):
    """Return the log, empty if there is none yet, or None if it cannot be read."""
    try:
        # The loader makes this folder on its first start.
        if not is_dir(ftp, LOADER_LOG.rsplit('/', 1)[0]):
            return b''
        return get(ftp, LOADER_LOG) or b''
    except FAILURES:
        return None


def start_loader(ftp, host, loader):
    """Send the loader to the ELF loader. A second copy exits by itself; its log says which case happened."""
    before = loader_log(ftp)
    try:
        with socket.create_connection((str(host), ELF_PORT), 10) as elf:
            elf.sendall(loader)
            elf.shutdown(socket.SHUT_WR)
            elf.settimeout(2)
            with suppress(OSError):  # the loader is sent; a timeout or reset here is no failure
                while elf.recv(4096):
                    pass
    except OSError:
        raise RuntimeError(f'The plugin is installed, but the loader could not be sent to the ELF loader on port '
                           f'{ELF_PORT}. Run your jailbreak again, then run this installer again.') from None
    for _ in range(10):
        log = loader_log(ftp)
        if before is None or log is None:
            break
        new = log[len(before):]
        if b'another ps4plugins daemon' in new:
            return 'The plugin loader was already running; no second copy was started.'
        if b'ps4plugins daemon starting' in new:
            return 'The plugin loader is running.'
        time.sleep(0.5)
    return 'The plugin loader was sent, but its start could not be confirmed.'


def setup_ps5(ftp, reopen, host, loader):
    if not is_dir(ftp, PLDMGR):
        print(start_loader(ftp, host, loader))
        print('No Payload Manager found, so the loader will NOT start by itself. '
              'Run this installer again after every PS5 restart, before you start Minecraft.')
        return
    try:
        install_autoload(ftp, reopen, loader, uuid4().hex[:12])
    except FAILURES:
        print('The plugin is installed, but its loader is not. Run this installer again.', file=sys.stderr)
        raise
    print(start_loader(ftp, host, loader))
    config = get(ftp, f'{PLDMGR}/pldmgr_config.txt') or b''
    if b'AUTOLOAD_ENABLED=1' in config.split():
        print('Payload Manager starts the loader after each jailbreak.')
    else:
        print('Turn on Autoload in Payload Manager, or the loader will not start after your next jailbreak.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dry-run', action='store_true',
                        help='download and verify the current official plugin without contacting a console')
    parser.add_argument('--file', metavar='PRX',
                        help='use a PRX you downloaded yourself; it must match the current official SHA-256')
    args = parser.parse_args()
    print(f'Flint and Steel installer {VERSION}')
    ca = verified_file(ROOT / 'lce-account-ca.pem', CA_SHA256)
    if args.dry_run:
        build, digest, _ = current_plugin(args.file)
        print(f'Verified official build {build} (SHA-256 {digest}).')
        return
    console, host = find_console()
    print(f'Using the {console} at {host}.')
    loader = verified_file(LOADER, LOADER_SHA256) if console == 'PS5' else None
    build, digest, plugin = current_plugin(args.file, console)
    print(f'Verified official build {build} (SHA-256 {digest}).')
    if console == 'PS4' and port_open(host, ELF_PORT):
        confirm(f'The console at {host} says it is a PS4, but it also has an ELF loader like a PS5. Is it a PS4?',
                'Nothing was installed. On a PS5, use ftpsrv as the FTP server.')
    confirm(f'Close Minecraft on the {console}. Is it closed?', 'Close Minecraft and run the installer again.')

    def connect():
        for pause in RETRY_PAUSES:
            time.sleep(pause)
            try:
                ftp = open_ftp(host, 35, PS5_BANNER if console == 'PS5' else PS4_BANNER)
                break
            except (OSError, EOFError, ftplib.error_temp):
                if pause == RETRY_PAUSES[-1]:
                    raise
                print(f'Reconnecting to {console} at {host}...')
        try:
            if console == 'PS5':
                raw_mode(ftp)
            return ftp
        except BaseException:
            ftp.close()
            raise

    with connect() as ftp:
        if console == 'PS5':
            if not is_dir(ftp, PLDMGR):
                confirm(f'No Payload Manager found. Is the console at {host} a PS5?', 'Nothing was installed.')
        backup = install(ftp, connect, digest, plugin, ca, exact=console == 'PS5')
        if backup:
            print(f'Configuration backup suffix: .bak-{backup}')
        if console == 'PS5':
            setup_ps5(ftp, connect, host, loader)
    if console == 'PS5':
        print('Done. Start Minecraft from the PS5 home screen and choose Update Later.')
    else:
        print('Done. Start Minecraft and choose Update Later if prompted.')
    print('Find EU LCE and its minigames under Play Game → Join.')


if __name__ == '__main__':
    try:
        main()
    except (OSError, EOFError, ValueError, RuntimeError, ftplib.Error) as exc:
        sys.exit(f'Install stopped: {exc}')
