"""Generate local-only TLS files; never installs a trust root automatically."""
import ipaddress
import os
from pathlib import Path
import secrets
import shutil
import subprocess
from tempfile import TemporaryDirectory

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


def find_openssl(explicit_path):
    executable = shutil.which(explicit_path or 'openssl')
    if executable:
        return Path(executable).resolve()
    if explicit_path:
        raise CommandError(f'OpenSSL executable not found: {explicit_path}')
    if os.name == 'nt' and (git := shutil.which('git')):
        # Git for Windows includes a native OpenSSL outside the usual PATH.
        bundled = Path(git).resolve().parent.parent / 'mingw64' / 'bin' / 'openssl.exe'
        if bundled.is_file():
            return bundled
    raise CommandError('Install OpenSSL and add it to PATH, or pass --openssl with its executable path.')


class Command(BaseCommand):
    help = 'Generate a local CA and HTTPS certificate for a private LAN IP (requires openssl).'

    def add_arguments(self, parser):
        parser.add_argument('--host', required=True, help='Private LAN IPv4 address of the computer running Qoyma')
        parser.add_argument('--openssl', help='Path to the OpenSSL executable')

    def handle(self, *args, **options):
        try:
            host = ipaddress.IPv4Address(options['host'])
        except ValueError as exc:
            raise CommandError('Use the LAN IPv4 address of the computer running Qoyma.') from exc
        if not host.is_private:
            raise CommandError('This development command only accepts private LAN addresses.')
        openssl = find_openssl(options['openssl'])
        folder = Path(settings.BASE_DIR) / '.scanner-tls'
        folder.mkdir(mode=0o700, exist_ok=True)
        public = folder / 'public'
        public.mkdir(exist_ok=True)

        has_ca = (folder / 'ca.pem').is_file()
        if has_ca != (folder / 'ca.key').is_file():
            raise CommandError('The local CA is incomplete. Restore the missing file or move .scanner-tls aside and trust the new CA.')

        old_umask = os.umask(0o077)
        try:
            with TemporaryDirectory(dir=folder) as directory:
                staging = Path(directory)
                self.generate_certificates(openssl, host, staging, folder if has_ca else staging)
                if not has_ca:
                    (staging / 'ca.key').replace(folder / 'ca.key')
                    (staging / 'ca.pem').replace(folder / 'ca.pem')
                (staging / 'server.key').replace(folder / 'server.key')
                (staging / 'server.pem').replace(folder / 'server.pem')
                (staging / 'qoyma-local-ca.cer').replace(public / 'qoyma-local-ca.cer')
        except subprocess.CalledProcessError as exc:
            raise CommandError(f'OpenSSL failed: {exc.stderr.decode(errors="replace").strip()}') from exc
        except OSError as exc:
            raise CommandError(f'Could not write scanner certificates: {exc}') from exc
        finally:
            os.umask(old_umask)
        self.stdout.write(self.style.SUCCESS(f'Local HTTPS certificate ready for {host}.'))
        self.stdout.write(f'Phone CA certificate: {public / "qoyma-local-ca.cer"}')
        self.stdout.write('Install and trust this certificate on the phone before opening the scanner.')

    def generate_certificates(self, openssl, host, staging, ca_folder):
        def run(*arguments):
            subprocess.run([openssl, *arguments], cwd=staging, check=True, capture_output=True)

        (staging / 'openssl.cnf').write_text(
            '[req]\ndistinguished_name=dn\n[dn]\n'
            '[scanner_ca]\nbasicConstraints=critical,CA:TRUE,pathlen:0\n'
            'keyUsage=critical,keyCertSign,cRLSign\nsubjectKeyIdentifier=hash\n'
            '[scanner_server]\nbasicConstraints=critical,CA:FALSE\n'
            'keyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\n'
            f'subjectAltName=DNS:localhost,IP:127.0.0.1,IP:{host}\n',
            encoding='ascii',
        )
        ca_cert = ca_folder / 'ca.pem'
        ca_key = ca_folder / 'ca.key'
        if ca_folder == staging:
            run('req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-sha256', '-days', '365',
                '-keyout', 'ca.key', '-out', 'ca.pem', '-subj', '/CN=Qoyma Local Scanner CA',
                '-config', 'openssl.cnf', '-extensions', 'scanner_ca')
        run('req', '-newkey', 'rsa:2048', '-nodes', '-keyout', 'server.key', '-out', 'server.csr',
            '-subj', '/CN=Qoyma Local Scanner', '-config', 'openssl.cnf')
        run('x509', '-req', '-in', 'server.csr', '-CA', ca_cert, '-CAkey', ca_key,
            '-set_serial', f'0x{secrets.token_hex(16)}', '-out', 'server.pem', '-days', '30', '-sha256',
            '-extfile', 'openssl.cnf', '-extensions', 'scanner_server')
        run('x509', '-in', ca_cert, '-outform', 'DER', '-out', 'qoyma-local-ca.cer')
