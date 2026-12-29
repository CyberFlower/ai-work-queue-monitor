import base64
import hashlib
import re
import socketserver
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler

from .render import TEMPLATE, render


def inline_hash(tag):
    text = re.search(rf"<{tag}>(.*?)</{tag}>", TEMPLATE, re.S)[1]
    return "'sha256-" + base64.b64encode(hashlib.sha256(text.encode()).digest()).decode() + "'"


# Only the page's own style and script may run, whatever a title or a summary contains.
CONTENT_SECURITY_POLICY = (f"default-src 'none'; connect-src 'self'; style-src {inline_hash('style')}; "
                           f"script-src {inline_hash('script')}; base-uri 'none'; form-action 'none'; "
                           "frame-ancestors 'none'")


class Handler(BaseHTTPRequestHandler):
    """Serves one page. BaseHTTPRequestHandler answers 501 to every method without a do_ method."""
    timeout = 20
    server_version, sys_version = "status", ""

    def log_message(self, format, *args):
        # Request lines and headers can contain sensitive text.
        pass

    def page_failed(self, error):
        print(type(error).__name__, file=sys.stderr)

    def do_GET(self):
        self.respond()

    def do_HEAD(self):
        self.respond()

    def respond(self):
        hosts = self.headers.get_all("Host") or []
        if len(hosts) != 1 or not self.server.allowed_host(hosts[0], self.client_address[0]):
            return self.send_error(HTTPStatus.FORBIDDEN)
        if self.path.split("?", 1)[0] != "/":
            return self.send_error(HTTPStatus.NOT_FOUND)
        try:
            body = render(self.server.build(self.server.project_dir, self.server.now())).encode("utf-8", "replace")
        except Exception as error:
            self.page_failed(error)
            return self.send_error(HTTPStatus.INTERNAL_SERVER_ERROR)
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", CONTENT_SECURITY_POLICY)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        if self.command == "GET":
            self.wfile.write(body)


class Server(socketserver.ThreadingTCPServer):
    handler = Handler
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, address, project_dir, build, now, allowed, allowed_host):
        self.project_dir = project_dir
        self.build = build
        self.now = now
        self.allowed = allowed
        self.allowed_host = allowed_host
        super().__init__(address, self.handler)

    def verify_request(self, request, client_address):
        return self.allowed(client_address[0])
