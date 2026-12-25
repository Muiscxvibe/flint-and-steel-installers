"""Tests for install_plugin.py with a mocked GitHub, in-memory console FTP, and local fake FTP and ELF loader ports."""

import builtins
from contextlib import contextmanager, redirect_stdout
import ftplib
import hashlib
import http.server
import importlib.util
import io
import json
from pathlib import Path
import re
import socket
import socketserver
import ssl
import sys
import tempfile
import threading
import unittest
from unittest import mock
import urllib.error

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('install_plugin', ROOT / 'install_plugin.py')
ip = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ip)

BUILD = 'r8-anticheat-20261201120000'
OLD_BUILD = 'r8-anticheat-20261119124942'
PRX = b'\x7fELF fake current plugin ' + bytes(range(256)) * 64
OLD_PRX = b'\x7fELF fake stale plugin'
SHA = hashlib.sha256(PRX).hexdigest()
CA = (ROOT / 'lce-account-ca.pem').read_bytes()


def manifest(build=BUILD, sha=SHA):
    return json.dumps({'schema': 1, 'current': build, 'builds': {build: {'prx_sha256': sha}},
                       'outdated_plugin_builds': [OLD_BUILD]}).encode()


class FakeGitHub(http.server.ThreadingHTTPServer):
    """Serves /raw/official-builds.json and /releases/download/<tag>/<asset> (302 -> /objects/...)."""

    def __init__(self):
        super().__init__(('127.0.0.1', 0), Handler)
        self.manifest = manifest()
        self.assets = {}            # (tag, name) -> bytes
        self.requests = []
        threading.Thread(target=self.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    @property
    def base(self):
        return f'http://127.0.0.1:{self.server_address[1]}'


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        gh = self.server
        gh.requests.append((self.path, self.headers.get('User-Agent')))
        parts = self.path.strip('/').split('/')
        if self.path == '/raw/official-builds.json' and gh.manifest is not None:
            return self.reply(200, gh.manifest)
        if parts[:2] == ['releases', 'download'] and len(parts) == 4 and (parts[2], parts[3]) in gh.assets:
            self.send_response(302)
            self.send_header('Location', f'/objects/{parts[2]}/{parts[3]}')
            self.end_headers()
            return None
        if parts[0] == 'objects' and len(parts) == 3 and (parts[1], parts[2]) in gh.assets:
            return self.reply(200, gh.assets[parts[1], parts[2]])
        return self.reply(404, b'Not Found')

    def reply(self, code, body):
        self.send_response(code)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class FakeFTP:
    """Just enough of ftplib.FTP for install(): an in-memory PS4 filesystem."""

    def __init__(self, files=None):
        self.files = dict(files or {})
        self.dirs = {'/', '/data'}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def mkd(self, path):
        if path in self.dirs:
            raise ftplib.error_perm('550 exists')
        self.dirs.add(path)

    def cwd(self, path):
        if path not in self.dirs:
            raise ftplib.error_perm('550 no such directory')

    def retrbinary(self, cmd, callback):
        path = cmd.split(' ', 1)[1]
        if path not in self.files:
            raise ftplib.error_perm('550 not found')
        callback(self.files[path])

    def storbinary(self, cmd, fp):
        self.files[cmd.split(' ', 1)[1]] = fp.read()

    def retrlines(self, cmd, callback):
        folder = cmd.split(' ', 1)[1].rstrip('/')
        for path, data in self.files.items():
            if path.rsplit('/', 1)[0] == folder:
                callback(f'-rw-r--r-- 1 root root {len(data)} Nov 21 12:00 {path.rsplit("/", 1)[1]}')

    def rename(self, source, target):
        self.files[target] = self.files.pop(source)

    def delete(self, path):
        if path not in self.files:
            raise ftplib.error_perm('550 not found')
        del self.files[path]


class GitHubTestCase(unittest.TestCase):
    def setUp(self):
        self.gh = FakeGitHub()
        self.addCleanup(self.gh.server_close)
        self.addCleanup(self.gh.shutdown)
        for name, value in (('MANIFEST_URL', f'{self.gh.base}/raw/official-builds.json'),
                            ('RELEASES', f'{self.gh.base}/releases/download')):
            patcher = mock.patch.object(ip, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def publish(self, build=BUILD, data=PRX):
        self.gh.assets[build, f'mc195_lce_session_{build}.prx'] = data

    def current(self, path=None):
        with redirect_stdout(io.StringIO()):
            return ip.current_plugin(path)


class DownloadTests(GitHubTestCase):
    def test_downloads_and_verifies_current_public_build(self):
        self.publish()
        self.publish(OLD_BUILD, OLD_PRX)
        self.assertEqual(self.current(), (BUILD, SHA, PRX))
        paths = [path for path, _ in self.gh.requests]
        self.assertEqual(paths[0], '/raw/official-builds.json')
        self.assertIn(f'/releases/download/{BUILD}/mc195_lce_session_{BUILD}.prx', paths)
        self.assertFalse(any(OLD_BUILD in path for path in paths))
        self.assertTrue(all(agent == ip.USER_AGENT for _, agent in self.gh.requests))

    def test_falls_back_to_auto_update_release_asset(self):
        self.gh.assets['session-plugin-v20261201120000', 'mc195_lce_session.prx'] = PRX
        self.assertEqual(self.current(), (BUILD, SHA, PRX))

    def test_refuses_when_current_build_is_not_public(self):
        # Draft releases answer 404 to anonymous downloads; an older public build must not be used.
        self.publish(OLD_BUILD, OLD_PRX)
        with self.assertRaisesRegex(RuntimeError, f'{BUILD} is not available for public download yet'):
            self.current()

    def test_refuses_checksum_mismatch(self):
        self.publish(data=PRX + b'tampered')
        with self.assertRaisesRegex(RuntimeError, 'failed its SHA-256 check'):
            self.current()

    def test_refuses_oversized_download(self):
        self.publish()
        with mock.patch.object(ip, 'MAX_PRX', len(PRX) - 1):
            with self.assertRaisesRegex(RuntimeError, 'larger than expected'):
                self.current()

    def test_refuses_missing_manifest(self):
        self.gh.manifest = None
        with self.assertRaisesRegex(RuntimeError, 'build list is missing'):
            self.current()

    def test_refuses_malformed_manifests(self):
        bad = [b'not json', b'[]', json.dumps({'current': BUILD, 'builds': {}}).encode(),
               manifest(sha='ABC'), manifest(build='../../evil'), manifest(build=5),
               json.dumps({'current': BUILD, 'builds': {BUILD: {'prx_sha256': None}}}).encode()]
        for body in bad:
            with self.subTest(body=body):
                self.gh.manifest = body
                with self.assertRaisesRegex(RuntimeError, 'could not be read'):
                    self.current()

    def test_server_error_is_reported(self):
        with mock.patch.object(ip, 'MANIFEST_URL', 'http://127.0.0.1:1/x'), \
                mock.patch('urllib.request.urlopen', side_effect=urllib.error.HTTPError('u', 503, 'busy', {}, None)):
            with self.assertRaisesRegex(RuntimeError, 'HTTP 503'):
                self.current()

    def test_offline_refuses_with_clear_message(self):
        with mock.patch('urllib.request.urlopen', side_effect=urllib.error.URLError(OSError('no route'))):
            with self.assertRaisesRegex(RuntimeError, 'Could not reach GitHub.*Nothing was installed'):
                self.current()

    def test_offline_during_plugin_download(self):
        real = ip.fetch

        def flaky(url, limit, timeout=60):
            if 'releases' in url:
                raise TimeoutError('timed out')
            return real(url, limit, timeout)
        with mock.patch.object(ip, 'fetch', flaky):
            with self.assertRaisesRegex(RuntimeError, 'Could not reach GitHub'):
                self.current()

    def test_certificate_error_uses_system_curl(self):
        cert_error = urllib.error.URLError(ssl.SSLCertVerificationError('unable to get local issuer'))
        done = mock.Mock(returncode=0, stdout=manifest() + b'\n200')
        with mock.patch('urllib.request.urlopen', side_effect=cert_error), \
                mock.patch.object(ip.shutil, 'which', return_value='/usr/bin/curl'), \
                mock.patch.object(ip.subprocess, 'run', return_value=done) as run:
            self.assertEqual(ip.official_build(), (BUILD, SHA))
        self.assertEqual(run.call_args.args[0][0], 'curl')
        with mock.patch('urllib.request.urlopen', side_effect=cert_error), \
                mock.patch.object(ip.shutil, 'which', return_value='/usr/bin/curl'), \
                mock.patch.object(ip.subprocess, 'run', return_value=mock.Mock(returncode=22, stdout=b'\n404')):
            with self.assertRaises(ip.NotFound):
                ip.fetch('https://example.invalid/x', 10)

    def test_explicit_file_must_match_current_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            good, stale = Path(tmp, 'good.prx'), Path(tmp, 'stale.prx')
            good.write_bytes(PRX)
            stale.write_bytes(OLD_PRX)
            self.assertEqual(self.current(str(good)), (BUILD, SHA, PRX))
            with self.assertRaisesRegex(RuntimeError, 'not the current official build'):
                self.current(str(stale))
        self.assertFalse(any('releases' in path for path, _ in self.gh.requests))

    def test_explicit_file_still_needs_the_official_list(self):
        with mock.patch('urllib.request.urlopen', side_effect=urllib.error.URLError(OSError('offline'))):
            with self.assertRaisesRegex(RuntimeError, 'Could not reach GitHub'):
                self.current(__file__)


class IniTests(unittest.TestCase):
    TARGET = f'{ip.PLUGIN_DIR}/mc195_lce_session_{SHA[:16]}.prx'

    def test_empty_ini(self):
        self.assertEqual(ip.with_plugin('', self.TARGET), f'[CUSA00265]\n{self.TARGET}=true\n')

    def test_disables_legacy_plugins_and_keeps_others(self):
        ini = ('[default]\n/data/GoldHEN/plugins/game_patch.prx=true\n[CUSA00265]\n'
               '/data/GoldHEN/plugins/lce_superplugin.prx=true\n'
               '/data/GoldHEN/plugins/mc195_lce_session_0123456789abcdef.prx=true\n'
               '/data/GoldHEN/plugins/other.prx=true\n[CUSA00001]\n/data/GoldHEN/plugins/lce_superplugin.prx=true\n')
        self.assertEqual(ip.with_plugin(ini, self.TARGET), (
            '[default]\n/data/GoldHEN/plugins/game_patch.prx=true\n[CUSA00265]\n'
            f'{self.TARGET}=true\n'
            '/data/GoldHEN/plugins/lce_superplugin.prx=false\n'
            '/data/GoldHEN/plugins/mc195_lce_session_0123456789abcdef.prx=false\n'
            '/data/GoldHEN/plugins/other.prx=true\n[CUSA00001]\n/data/GoldHEN/plugins/lce_superplugin.prx=true\n'))

    def test_reinstall_is_idempotent(self):
        once = ip.with_plugin('[CUSA00265]\n', self.TARGET)
        self.assertEqual(ip.with_plugin(once, self.TARGET), once)


class EndToEndTests(GitHubTestCase):
    def run_main(self, ftp, *argv, answer='y'):
        out = io.StringIO()
        with mock.patch.object(sys, 'argv', ['install_plugin.py', *argv]), \
                mock.patch.object(builtins, 'input', return_value=answer), \
                mock.patch.object(ip, 'find_console', return_value=('PS4', '192.168.1.50')) as find, \
                mock.patch.object(ip, 'open_ftp', return_value=ftp), redirect_stdout(out):
            ip.main()
        return out.getvalue(), find

    def test_fresh_install_of_current_build(self):
        self.publish()
        ftp = FakeFTP()
        output, _ = self.run_main(ftp)
        target = f'{ip.PLUGIN_DIR}/mc195_lce_session_{SHA[:16]}.prx'
        self.assertEqual(ftp.files[target], PRX)
        self.assertEqual(ftp.files[ip.CA], CA)
        self.assertEqual(ftp.files[ip.INI].decode(), f'[CUSA00265]\n{target}=true\n')
        self.assertEqual(ftp.files[ip.SERVERS],
                         b'EU LCE|185.36.205.4|7865\n'
                         b'EU LCE Battle|185.36.205.4|7865|mg=1\n'
                         b'EU LCE Tumble|185.36.205.4|7865|mg=2\n'
                         b'EU LCE Glide|185.36.205.4|7865|mg=3\n')
        account = ftp.files[ip.ACCOUNT].decode().splitlines()
        self.assertEqual(account[:3], [ip.SERVER, str(ip.SERVER_PORT), f'https://{ip.SERVER}:{ip.SERVER_PORT}/v1/auth'])
        self.assertRegex(account[3], r'^[0-9a-f]{64}$')
        self.assertFalse([path for path in ftp.files if '.tmp' in path or '.bak-' in path])
        self.assertIn(f'Verified official build {BUILD}', output)
        self.assertIn('Done.', output)

    def test_upgrade_replaces_stale_plugin_and_keeps_identity(self):
        self.publish()
        identity = 'ab' * 32
        old_target = f'{ip.PLUGIN_DIR}/mc195_lce_session_{hashlib.sha256(OLD_PRX).hexdigest()[:16]}.prx'
        ftp = FakeFTP({old_target: OLD_PRX,
                       ip.INI: f'﻿[CUSA00265]\n{old_target}=true\n'.encode(),
                       ip.ACCOUNT: f'1.2.3.4\n1\nhttps://1.2.3.4:1/v1/auth\n{identity}\n'.encode()})
        ftp.dirs |= {ip.GOLDHEN, ip.PLUGIN_DIR}
        output, _ = self.run_main(ftp)
        target = f'{ip.PLUGIN_DIR}/mc195_lce_session_{SHA[:16]}.prx'
        self.assertEqual(ftp.files[target], PRX)
        self.assertEqual(ftp.files[ip.INI].decode(), f'[CUSA00265]\n{target}=true\n{old_target}=false\n')
        self.assertEqual(ftp.files[ip.ACCOUNT].decode().splitlines()[3], identity)
        backups = [path for path in ftp.files if '.bak-' in path]
        self.assertEqual(len(backups), 2)        # plugins.ini + account
        self.assertIn('Configuration backup suffix', output)

    def test_not_public_never_touches_the_ps4(self):
        self.publish(OLD_BUILD, OLD_PRX)
        with self.assertRaisesRegex(RuntimeError, 'not available for public download'):
            with redirect_stdout(io.StringIO()), mock.patch.object(sys, 'argv', ['install_plugin.py']), \
                    mock.patch.object(ip, 'find_console', return_value=('PS4', '192.168.1.50')), \
                    mock.patch.object(ip, 'open_ftp') as connect, mock.patch.object(builtins, 'input') as ask:
                ip.main()
        connect.assert_not_called()
        ask.assert_not_called()

    def test_dry_run_downloads_but_skips_ps4(self):
        self.publish()
        output, find = self.run_main(FakeFTP(), '--dry-run')
        find.assert_not_called()
        self.assertIn(f'Verified official build {BUILD}', output)

    def test_failed_config_write_restores_previous_files(self):
        self.publish()
        ini = b'[CUSA00265]\n/data/GoldHEN/plugins/x.prx=true\n'
        ftp = FakeFTP({ip.INI: ini})
        real = ftp.rename

        def broken(source, target):
            if target == ip.INI and self.broken:
                self.broken = False
                raise ftplib.error_perm('550 denied')
            real(source, target)
        self.broken = True
        ftp.rename = broken
        with self.assertRaises(ftplib.error_perm):
            self.run_main(ftp)
        self.assertEqual(ftp.files[ip.INI], ini)
        self.assertNotIn(ip.SERVERS, ftp.files)


PS5_BUILD = 'r10-public-20261201120031'
SELF = b'\x4f\x15\x3d\x1d'
PS5_PRX = SELF + b'fake PS5 plugin ' * 100
PS5_SHA = hashlib.sha256(PS5_PRX).hexdigest()
LOADER = (ROOT / 'ps5-loader' / 'ps4plugins.elf').read_bytes()
LOADER_PATH = f'{ip.LOADER_DIR}/ps4plugins.elf'


class FakePS5FTP(FakeFTP):
    '''ftpsrv: while SELF mode is on (the default), signed files are read and listed as smaller ELF files.'''

    def __init__(self, files=None, payload_manager=True):
        super().__init__(files)
        self.self2elf = True
        self.dirs |= {'/data/ps5-plugin-port'}
        if payload_manager:
            self.dirs.add(ip.PLDMGR)

    def sendcmd(self, cmd):
        assert cmd == 'SELF'
        self.self2elf = not self.self2elf
        return f'200 SELF transfer mode {"enabled" if self.self2elf else "disabled"}'

    def shown(self, data):
        return data[32:] if self.self2elf and data.startswith(SELF) else data

    def retrbinary(self, cmd, callback):
        super().retrbinary(cmd, lambda data: callback(self.shown(data)))

    def retrlines(self, cmd, callback):
        stored, self.files = self.files, {path: self.shown(data) for path, data in self.files.items()}
        try:
            super().retrlines(cmd, callback)
        finally:
            self.files = stored


class FakeElfLoader(socketserver.ThreadingTCPServer):
    '''Receives a payload and, like ps4plugins, writes to its log whether it started or one already ran.'''

    def __init__(self, ftp, running=False):
        super().__init__(('127.0.0.1', 0), ElfHandler)
        self.ftp, self.running, self.received = ftp, running, []
        threading.Thread(target=self.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True).start()


class ElfHandler(socketserver.BaseRequestHandler):
    def handle(self):
        data = b''.join(iter(lambda: self.request.recv(65536), b''))
        server = self.server
        server.received.append(data)
        line = b'another ps4plugins daemon holds port 9023, exiting' if server.running \
            else b'ps4plugins daemon starting (pid 9)'
        server.ftp.files[ip.LOADER_LOG] = server.ftp.files.get(ip.LOADER_LOG, b'') + b'1 ' + line + b'\n'


class PS5Tests(GitHubTestCase):
    def setUp(self):
        super().setUp()
        data = json.loads(manifest())
        data['current_ps5'] = PS5_BUILD
        data['builds'][PS5_BUILD] = {'prx_sha256': PS5_SHA}
        self.gh.manifest = json.dumps(data).encode()
        self.publish()
        self.publish(PS5_BUILD, PS5_PRX)

    def run_ps5(self, ftp, running=False, answers=('y', 'y')):
        loader = FakeElfLoader(ftp, running)
        self.addCleanup(loader.server_close)
        self.addCleanup(loader.shutdown)
        out = io.StringIO()
        with mock.patch.object(sys, 'argv', ['install_plugin.py']), mock.patch.object(ip, 'ELF_PORT', loader.server_address[1]), \
                mock.patch.object(builtins, 'input', side_effect=answers), \
                mock.patch.object(ip, 'find_console', return_value=('PS5', '127.0.0.1')), \
                mock.patch.object(ip, 'open_ftp', return_value=ftp), redirect_stdout(out):
            ip.main()
        return out.getvalue(), loader

    def test_fresh_install_and_autoload_appends(self):
        before = b'local/sspi-receiver\n!1000\nlocal/elf-arsenal'
        ftp = FakePS5FTP({ip.AUTOLOAD: before, f'{ip.PLDMGR}/pldmgr_config.txt': b'AUTOLOAD_ENABLED=1\n'})
        output, loader = self.run_ps5(ftp)
        target = f'{ip.PLUGIN_DIR}/mc195_lce_session_{PS5_SHA[:16]}.prx'
        self.assertEqual(ftp.files[target], PS5_PRX)
        self.assertFalse(ftp.self2elf)
        self.assertEqual(ftp.files[ip.CA], CA)
        self.assertEqual(ftp.files[ip.INI].decode(), f'[CUSA00265]\n{target}=true\n')
        self.assertEqual(ftp.files[LOADER_PATH], LOADER)
        self.assertEqual(ftp.files[ip.AUTOLOAD], before + b'\nlocal/ps4plugins\n')
        self.assertEqual([data for path, data in ftp.files.items() if path.startswith(f'{ip.AUTOLOAD}.bak-')], [before])
        self.assertEqual(loader.received, [LOADER])
        self.assertIn('loader is running', output)
        self.assertIn('starts the loader after each jailbreak', output)
        self.assertIn('from the PS5 home screen', output)
        self.assertNotIn('Arsenal', output)

    def test_second_run_adds_nothing_and_reports_running_loader(self):
        ftp = FakePS5FTP({ip.AUTOLOAD: b'local/ps4plugins\r\n', LOADER_PATH: LOADER})
        output, _ = self.run_ps5(ftp, running=True)
        self.assertEqual(ftp.files[ip.AUTOLOAD], b'local/ps4plugins\r\n')
        self.assertFalse([path for path in ftp.files if '.bak-' in path])
        self.assertIn('already running', output)
        self.assertIn('Turn on Autoload', output)

    def test_other_loader_version_is_backed_up(self):
        ftp = FakePS5FTP({LOADER_PATH: b'older loader'})
        self.run_ps5(ftp)
        self.assertEqual(ftp.files[LOADER_PATH], LOADER)
        self.assertIn(b'older loader', [data for path, data in ftp.files.items() if '.elf.bak-' in path])
        self.assertEqual(ftp.files[ip.AUTOLOAD], b'local/ps4plugins\n')

    def test_without_payload_manager(self):
        ftp = FakePS5FTP(payload_manager=False)
        output, loader = self.run_ps5(ftp, answers=('y', 'y'))
        self.assertEqual(loader.received, [LOADER])
        self.assertFalse([path for path in ftp.files if path.startswith(ip.PLDMGR)])
        self.assertIn('Run this installer again after every PS5 restart', output)

    def test_unconfirmed_console_is_left_alone(self):
        ftp = FakePS5FTP(payload_manager=False)
        with self.assertRaisesRegex(RuntimeError, 'Nothing was installed'):
            self.run_ps5(ftp, answers=('y', 'n'))
        self.assertEqual(ftp.files, {})

    def test_minecraft_open_stops_before_connecting(self):
        ftp = FakePS5FTP()
        with self.assertRaisesRegex(RuntimeError, 'Close Minecraft'):
            self.run_ps5(ftp, answers=('n',))
        self.assertEqual(ftp.files, {})

    def test_no_ps5_build_never_uses_the_ps4_build(self):
        self.gh.manifest = manifest()
        ftp = FakePS5FTP()
        with self.assertRaisesRegex(RuntimeError, 'No official PS5 plugin build is published yet'):
            self.run_ps5(ftp)
        self.assertEqual(ftp.files, {})
        self.assertFalse(any('releases' in path for path, _ in self.gh.requests))

    def test_ftpsrv_without_self_command_is_refused(self):
        ftp = FakePS5FTP()
        ftp.sendcmd = mock.Mock(side_effect=ftplib.error_perm('502 Command not recognized'))
        with self.assertRaisesRegex(RuntimeError, 'Update ftpsrv'):
            self.run_ps5(ftp)
        self.assertEqual(ftp.files, {})


class FakeBanner(socketserver.ThreadingTCPServer):
    def __init__(self, greeting):
        super().__init__(('127.0.0.1', 0), BannerHandler)
        self.greeting = greeting
        threading.Thread(target=self.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True).start()


class BannerHandler(socketserver.StreamRequestHandler):
    def handle(self):
        self.wfile.write(self.server.greeting)
        for line in self.rfile:
            self.wfile.write(b'230 ok\r\n' if line.startswith((b'USER', b'PASS')) else b'250 ok\r\n')
            if line.startswith(b'QUIT'):
                return


FTPSRV = (b'220-Welcome to ftpsrv.elf running on pid 90\r\n220-Version: v0.23\r\n'
          b'220 Service is ready\r\n')


class DetectionTests(unittest.TestCase):
    def probe(self, greeting, elf_loader):
        server = FakeBanner(greeting)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with mock.patch.object(ip, 'FTP_PORT', server.server_address[1]), \
                mock.patch.object(ip, 'port_open', return_value=elf_loader):
            return ip.probe('127.0.0.1')

    def test_banners(self):
        self.assertEqual(self.probe(b'220 GoldHEN FTP server\r\n', True), ('PS4', '127.0.0.1'))
        self.assertEqual(self.probe(FTPSRV, True), ('PS5', '127.0.0.1'))
        self.assertEqual(self.probe(FTPSRV, False), ('ftpsrv', '127.0.0.1'))
        self.assertIsNone(self.probe(b'220 some NAS\r\n', True))

    def test_port_open(self):
        with socket.create_server(('127.0.0.1', 0)) as server:
            port = server.getsockname()[1]
            self.assertTrue(ip.port_open('127.0.0.1', port))
        self.assertFalse(ip.port_open('127.0.0.1', port))

    def find(self, consoles, loaders=(), answer='1'):
        with mock.patch.object(ip, 'local_ip', return_value=ip.ipaddress.IPv4Address('10.0.0.2')), \
                mock.patch.object(ip, 'probe', side_effect=lambda host: consoles.get(str(host))), \
                mock.patch.object(ip, 'port_open', side_effect=lambda host, port: str(host) in loaders), \
                mock.patch.object(builtins, 'input', return_value=answer), redirect_stdout(io.StringIO()):
            return ip.find_console()

    def test_asks_when_several_consoles(self):
        both = {'10.0.0.5': ('PS4', '10.0.0.5'), '10.0.0.9': ('PS5', '10.0.0.9')}
        self.assertEqual(self.find(both, answer='2'), ('PS5', '10.0.0.9'))
        for answer in ('', '3', 'ps5'):
            with self.assertRaisesRegex(RuntimeError, 'No console chosen'):
                self.find(both, answer=answer)

    def test_reasons_when_nothing_usable(self):
        with self.assertRaisesRegex(RuntimeError, 'no ELF loader on port 9021'):
            self.find({'10.0.0.9': ('ftpsrv', '10.0.0.9')})
        with self.assertRaisesRegex(RuntimeError, 'no FTP server'):
            self.find({}, loaders=('10.0.0.9',))
        with self.assertRaisesRegex(RuntimeError, 'No console found'):
            self.find({})


class PackagingTests(unittest.TestCase):
    def test_no_bundled_plugin_or_build_pin(self):
        source = (ROOT / 'install_plugin.py').read_text() + (ROOT / 'install_plugin.ps1').read_text()
        self.assertFalse(re.search(r'(?<!official-)builds\.json', source), 'installer still reads builds.json')
        self.assertNotIn('plugins/mc195_lce_session.prx', source)
        self.assertFalse((ROOT / 'builds.json').exists())

    def test_both_installers_use_the_same_sources(self):
        ps1 = (ROOT / 'install_plugin.ps1').read_text()
        self.assertIn(f"$PluginRepo = '{ip.PLUGIN_REPO}'", ps1)
        self.assertIn('https://raw.githubusercontent.com/$PluginRepo/main/official-builds.json', ps1)
        self.assertIn('https://github.com/$PluginRepo/releases/download', ps1)
        self.assertIn('"$Releases/$build/mc195_lce_session_$build.prx"', ps1)
        self.assertIn('"$Releases/session-plugin-v$($Matches[0])/mc195_lce_session.prx"', ps1)
        self.assertIn(f"$UserAgent = '{ip.USER_AGENT}'", ps1)
        self.assertIn(f"$CaHash = '{ip.CA_SHA256}'", ps1)
        self.assertEqual(hashlib.sha256(CA).hexdigest(), ip.CA_SHA256)
        self.assertIn(f"$Version = '{ip.VERSION}'", ps1)
        self.assertIn(f"$LoaderHash = '{ip.LOADER_SHA256}'", ps1)
        self.assertEqual(hashlib.sha256(LOADER).hexdigest(), ip.LOADER_SHA256)


if __name__ == '__main__':
    unittest.main()
