"""Development HTTPS server for camera testing on the local network."""
import ssl
from pathlib import Path

from django.conf import settings
from django.contrib.staticfiles.management.commands.runserver import Command as RunServer
from django.core.management.base import CommandError
from django.core.servers.basehttp import WSGIServer


class Command(RunServer):
    help = 'Run local development HTTPS after setup_scanner_tls. Not a production server.'
    protocol = 'https'

    def get_handler(self, *args, **options):
        # Serve local assets even if the normal application runs with DEBUG=False.
        options['insecure_serving'] = True
        return super().get_handler(*args, **options)

    def inner_run(self, *args, **options):
        folder = Path(settings.BASE_DIR) / '.scanner-tls'
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        try:
            context.load_cert_chain(folder / 'server.pem', folder / 'server.key')
        except OSError as exc:
            raise CommandError('Could not load the local TLS certificate. Run setup_scanner_tls --host <LAN-IP>.') from exc

        class LocalTLSServer(WSGIServer):
            def setup_environ(self):
                super().setup_environ()
                self.base_environ['HTTPS'] = 'on'

            def finish_request(self, request, client_address):
                # Handshake in the request thread so one connection cannot block the listener.
                try:
                    connection = context.wrap_socket(request, server_side=True)
                except OSError:
                    return
                with connection:
                    super().finish_request(connection, client_address)

        self.server_cls = LocalTLSServer
        return super().inner_run(*args, **options)
