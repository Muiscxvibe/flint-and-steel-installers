"""Run install_plugin.ps1 through its launcher in Windows PowerShell against fake consoles on this computer.

The tests use a copy of the installer in which only the addresses are changed: GitHub, the ports, and the network to
search (127.0.0.0/24). Everything else is the file that players run. Skipped where there is no Windows."""

import contextlib
import hashlib
import json
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest

try:
    from tests import test_install_plugin as base
except ImportError:
    import test_install_plugin as base

ip = base.ip
LAUNCHER = 'Install Plugin (Windows).bat'
INI_TEXT = base.FtpSrvTests.INI_TEXT
AUTOLOAD_LIST = base.FtpSrvTests.LIST
IDENTITY = 'ab' * 32
ACCOUNT = f'1.2.3.4\n1\nhttps://1.2.3.4:1/v1/auth\n{IDENTITY}\n'.encode()


def closed_port():
    with socket.create_server(('127.0.0.1', 0)) as server:
        return server.getsockname()[1]


@unittest.skipUnless(sys.platform == 'win32', 'needs Windows PowerShell')
class PowerShellTests(base.GitHubTestCase):
    def setUp(self):
        super().setUp()
        self.publish_ps5()

    def console(self, files, replies=None, ps4=False, dirs=(ip.PLDMGR,)):
        srv = base.FtpSrv(files, replies, () if ps4 else dirs, ps4=ps4)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return srv

    def loader(self, srv, running=False):
        loader = base.FakeElfLoader(srv, running)
        self.addCleanup(loader.server_close)
        self.addCleanup(loader.shutdown)
        return loader

    def run_installer(self, srv, loader=None, answers='y\ny\ny\n', ftp_port=None, own='127.0.0.254'):
        elf_port = loader.server_address[1] if loader else closed_port()
        source = (base.ROOT / 'install_plugin.ps1').read_text(encoding='ascii')
        for old, new in ((ip.FTPSRV_URL, self.gh.base + '/releases/download/test/ftp'),
                         (ip.FTPSRV_SHA, hashlib.sha256(b'test ftp').hexdigest()),
                         ('$FtpPort = 2121\n', f'$FtpPort = {ftp_port or srv.server_address[1]}\n'),
                         ('$ElfPort = 9021\n', f'$ElfPort = {elf_port}\n'),
                         ('"https://raw.githubusercontent.com/$PluginRepo/main/official-builds.json"',
                          f"'{self.gh.base}/raw/official-builds.json'"),
                         ('"https://github.com/$PluginRepo/releases/download"', f"'{self.gh.base}/releases/download'"),
                         ('$route.Client.LocalEndPoint.Address.ToString()', f"'{own}'"),
                         (r"'^(10\.|", r"'^(127\.|10\.|"),
                         (r"'^(10\.\d+|", r"'^(127\.0|10\.\d+|")):
            self.assertEqual(source.count(old), 1, old)
            source = source.replace(old, new)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp, 'Flint and Steel (test)')
            shutil.copytree(base.ROOT / 'ps5-loader', folder / 'ps5-loader')
            for name in (LAUNCHER, 'lce-account-ca.pem'):
                shutil.copy(base.ROOT / name, folder / name)
            (folder / 'install_plugin.ps1').write_text(source, encoding='ascii', newline='\n')
            done = subprocess.run([str(folder / LAUNCHER)], input=answers, capture_output=True, text=True,
                                  timeout=400, check=False)
        self.output = done.stdout + done.stderr
        return done.returncode

    def assert_installed(self, srv, code, prx, sha):
        self.assertEqual(code, 0, self.output)
        self.assertIn('Done.', self.output)
        self.assertNotIn('WARNING', self.output)
        target = f'{ip.PLUGIN_DIR}/mc195_lce_session_{sha[:16]}.prx'
        self.assertEqual(srv.files[target], prx)
        self.assertEqual(srv.files[ip.INI].decode(), ip.with_plugin(INI_TEXT.decode(), target))
        self.assertEqual(srv.files[ip.CA], base.CA)
        self.assertEqual(srv.files[ip.SERVERS],
                         ''.join(f'{name}|{ip.SERVER}|{ip.SERVER_PORT}{route}\n' for name, route in ip.SERVER_LIST).encode())
        account = srv.files[ip.ACCOUNT].decode().splitlines()
        self.assertEqual(account, [ip.SERVER, str(ip.SERVER_PORT), f'https://{ip.SERVER}:{ip.SERVER_PORT}/v1/auth',
                                   IDENTITY])
        self.assertFalse([path for path in srv.files if path.endswith('.tmp')])

    def backups(self, srv, path):
        return [data for name, data in srv.files.items() if name.startswith(f'{path}.bak-')]

    def test_ps4_install_and_second_run(self):
        srv = self.console({ip.INI: INI_TEXT, ip.ACCOUNT: ACCOUNT}, ps4=True)
        self.assert_installed(srv, self.run_installer(srv), base.PRX, base.SHA)
        self.assertIn('Using the PS4 at 127.0.0.1.', self.output)
        self.assertNotIn('ELF loader', self.output)
        self.assertEqual(self.backups(srv, ip.INI), [INI_TEXT])
        self.assertEqual(self.backups(srv, ip.ACCOUNT), [ACCOUNT])
        before = dict(srv.files)
        self.assert_installed(srv, self.run_installer(srv), base.PRX, base.SHA)
        self.assertEqual(srv.files, before)

    def test_ps4_without_any_files(self):
        srv = self.console({}, ps4=True)
        self.assertEqual(self.run_installer(srv), 0, self.output)
        self.assertRegex(srv.files[ip.ACCOUNT].decode().splitlines()[3], '^[0-9a-f]{64}$')
        self.assertFalse([path for path in srv.files if '.bak-' in path or path.endswith('.tmp')])

    def test_ps4_with_an_elf_loader_is_asked_about(self):
        srv = self.console({}, ps4=True)
        self.assertEqual(self.run_installer(srv, self.loader(srv), 'n\n'), 1, self.output)
        self.assertIn('Nothing was installed', self.output)
        self.assertEqual(srv.files, {})

    def test_ps5_install_and_second_run(self):
        for replies in (base.FtpSrv.V023, base.FtpSrv.NEWER):
            with self.subTest(replies=replies):
                files = {ip.INI: INI_TEXT, ip.ACCOUNT: ACCOUNT, ip.AUTOLOAD: AUTOLOAD_LIST,
                         base.LOADER_PATH: b'older loader', f'{ip.PLDMGR}/pldmgr_config.txt': b'AUTOLOAD_ENABLED=1\n'}
                srv = self.console(files, replies)
                loader = self.loader(srv)
                self.assert_installed(srv, self.run_installer(srv, loader), base.PS5_PRX, base.PS5_SHA)
                self.assertIn('Using the PS5 at 127.0.0.1.', self.output)
                self.assertIn('The plugin loader is running.', self.output)
                self.assertIn('starts the loader after each jailbreak', self.output)
                self.assertEqual(srv.files[ip.AUTOLOAD], AUTOLOAD_LIST + b'\nlocal/ps4plugins\n')
                self.assertEqual(srv.files[base.LOADER_PATH], base.LOADER)
                self.assertEqual(self.backups(srv, ip.AUTOLOAD), [AUTOLOAD_LIST])
                self.assertEqual(self.backups(srv, base.LOADER_PATH), [b'older loader'])
                self.assertEqual(loader.received, [base.LOADER])
                loader.running = True
                before = {path: data for path, data in srv.files.items() if path != ip.LOADER_LOG}
                self.assert_installed(srv, self.run_installer(srv, loader), base.PS5_PRX, base.PS5_SHA)
                self.assertIn('already running', self.output)
                self.assertEqual({path: data for path, data in srv.files.items() if path != ip.LOADER_LOG}, before)

    def late_port(self, srv, delay):
        """A port that stays closed for delay seconds and then leads to srv: a console the search misses."""
        port = closed_port()

        def pipe(source, target):
            with contextlib.suppress(OSError):
                while data := source.recv(65536):
                    target.sendall(data)
            for end in (source, target):
                with contextlib.suppress(OSError):
                    end.shutdown(socket.SHUT_RDWR)

        def serve():
            if callable(delay):
                delay()
            else:
                time.sleep(delay)
            with socket.create_server(('127.0.0.1', port)) as server:
                while True:
                    client, _ = server.accept()
                    back = socket.create_connection(srv.server_address)
                    for pair in ((client, back), (back, client)):
                        threading.Thread(target=pipe, args=pair, daemon=True).start()

        threading.Thread(target=serve, daemon=True).start()
        return port

    def test_ps5_that_the_search_missed(self):
        srv = self.console({ip.INI: INI_TEXT, ip.ACCOUNT: ACCOUNT})
        code = self.run_installer(srv, self.loader(srv), ftp_port=self.late_port(srv, 9))
        self.assertIn('Waiting for the FTP server at 127.0.0.1', self.output)
        self.assert_installed(srv, code, base.PS5_PRX, base.PS5_SHA)

    def test_ps5_starts_missing_ftp(self):
        srv = self.console({ip.INI: INI_TEXT, ip.ACCOUNT: ACCOUNT})
        loader = self.loader(srv)
        self.gh.assets['test', 'ftp'] = b'test ftp'

        def wait_for_start():
            for _ in range(900):
                if loader.received == [b'test ftp']:
                    return
                time.sleep(0.1)
            raise TimeoutError()

        code = self.run_installer(srv, loader, ftp_port=self.late_port(srv, wait_for_start))
        self.assert_installed(srv, code, base.PS5_PRX, base.PS5_SHA)
        self.assertEqual(loader.received, [b'test ftp', base.LOADER])

    def test_ps5_without_an_answering_ftp_server(self):
        srv = self.console({})
        self.assertEqual(self.run_installer(srv, self.loader(srv), answers='\n', ftp_port=closed_port()), 1, self.output)
        self.assertIn('does not answer on FTP port', self.output)
        self.assertEqual(srv.files, {})

    def test_typed_address(self):
        srv = self.console({ip.INI: INI_TEXT, ip.ACCOUNT: ACCOUNT}, ps4=True)
        code = self.run_installer(srv, answers='127.0.0.1\ny\n', own='127.0.9.254')   # the search looks at another network
        self.assert_installed(srv, code, base.PRX, base.SHA)
        for answer, text in (('\n', 'No console found. PS4'), ('8.8.8.8\n', 'not an address on a home network')):
            self.assertEqual(self.run_installer(srv, answers=answer, ftp_port=closed_port(), own='127.0.9.254'), 1, self.output)
            self.assertIn(text, self.output)

    def test_ps5_without_payload_manager(self):
        srv = self.console({}, dirs=())
        self.assertEqual(self.run_installer(srv, self.loader(srv), 'y\nn\n'), 1, self.output)
        self.assertEqual(srv.files, {})
        self.assertEqual(self.run_installer(srv, self.loader(srv)), 0, self.output)
        self.assertIn('Run this installer again after every PS5 restart', self.output)
        self.assertFalse([path for path in srv.files if path.startswith(ip.PLDMGR)])

    def test_ps5_without_an_official_build(self):
        data = json.loads(self.gh.manifest)
        del data['current_ps5']
        self.gh.manifest = json.dumps(data).encode()
        srv = self.console({})
        self.assertEqual(self.run_installer(srv, self.loader(srv)), 1, self.output)
        self.assertIn('No official PS5 plugin build is published yet', self.output)
        self.assertEqual(srv.files, {})

    def test_a_failure_puts_the_old_files_back(self):
        old = {ip.INI: INI_TEXT, ip.ACCOUNT: ACCOUNT}
        ps5 = {**old, ip.AUTOLOAD: AUTOLOAD_LIST, base.LOADER_PATH: b'older loader'}
        plugin = f'{ip.PLUGIN_DIR}/mc195_lce_session_[0-9a-f]+.prx'
        for ps4, rule, path in ((True, 'cut', plugin), (True, 'cut', ip.INI), (True, 'refuse', ip.INI),
                                (False, 'cut', plugin), (False, 'cut', ip.INI), (False, 'refuse', ip.INI),
                                (False, 'cut', base.LOADER_PATH), (False, 'cut', ip.AUTOLOAD),
                                (False, 'refuse', ip.AUTOLOAD)):
            with self.subTest(ps4=ps4, rule=rule, path=path):
                srv = self.console(old if ps4 else ps5, ps4=ps4)
                setattr(srv, rule, ('STOR', rf'{path}\.flint-') if rule == 'cut' else ('RNTO', f'{path}$'))
                self.assertEqual(self.run_installer(srv, None if ps4 else self.loader(srv)), 1, self.output)
                self.assertIsNone(getattr(srv, rule), 'the failure did not happen')
                self.assertIn('Install stopped.', self.output)
                self.assertNotIn('Restore failed', self.output)
                self.assertFalse([name for name in srv.files if name.endswith('.tmp')], self.output)
                if path in (ip.AUTOLOAD, base.LOADER_PATH):
                    self.assertIn('its loader is not', self.output)
                    self.assertEqual({name: srv.files[name] for name in (ip.AUTOLOAD, base.LOADER_PATH)},
                                     {name: ps5[name] for name in (ip.AUTOLOAD, base.LOADER_PATH)})
                else:
                    left = {name: data for name, data in srv.files.items() if '.bak-' not in name and '/mc195_' not in name}
                    self.assertEqual(left, old if ps4 else ps5)


if __name__ == '__main__':
    unittest.main()
