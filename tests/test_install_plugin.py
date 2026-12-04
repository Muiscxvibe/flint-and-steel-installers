"""Tests for install_plugin.py with a mocked GitHub (local HTTP server) and an in-memory GoldHEN FTP."""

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
                mock.patch.object(ip, 'find_console', return_value='192.168.1.50') as find, \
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
                    mock.patch.object(ip, 'find_console') as find, mock.patch.object(builtins, 'input') as ask:
                ip.main()
        find.assert_not_called()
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


if __name__ == '__main__':
    unittest.main()
