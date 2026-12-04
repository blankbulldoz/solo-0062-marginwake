import logging
import re
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from . import assets, routes
from .codec import decode, encode
from .errors import Problem

MAX_BODY = 4 * 1024 * 1024
HOST = re.compile(r'(?:127\.0\.0\.1|localhost)(?::[0-9]{1,5})?\Z', re.I)


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(15)
        super().setup()

    def do_GET(self):
        self.respond('GET')

    def do_POST(self):
        self.respond('POST')

    def respond(self, method):
        try:
            if not HOST.fullmatch(self.headers.get('Host', '')):
                raise Problem('请通过本机环回地址访问', 403)
            target = urlsplit(self.path)
            if target.netloc or target.scheme:
                raise Problem('请求地址无效')
            if target.path.startswith(routes.PREFIX + '/'):
                body = self.read_body() if method == 'POST' else None
                result, status, attachment = routes.handle_route(self.server.service, method, target.path, target.query, body)
                self.json_response(status, result, attachment)
            elif method == 'GET':
                payload, mime = assets.load(target.path)
                self.send_payload(200, payload, mime)
            else:
                raise Problem('入口不存在', 404)
        except Problem as exc:
            body = {'error': str(exc)}
            if isinstance(exc.details, dict):
                for key, value in exc.details.items():
                    if key != 'error':
                        body[key] = value
            self.json_response(exc.status, body)
        except (ValueError, TimeoutError):
            self.json_response(400, {'error': '请求格式错误或读取超时'})
        except sqlite3.OperationalError as exc:
            if getattr(exc, 'sqlite_errorcode', 0) in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
                self.json_response(503, {'error': '工作区正在写入，请稍后重试'})
            else:
                logging.exception('工作区访问失败')
                self.json_response(500, {'error': '无法访问工作区'})
        except (BrokenPipeError, ConnectionResetError):
            return

    def read_body(self):
        if self.headers.get_content_type() != 'application/json':
            raise Problem('请使用 application/json 提交', 415)
        if self.headers.get('Transfer-Encoding') or len(self.headers.get_all('Content-Length') or []) != 1:
            raise Problem('请求需要唯一的内容长度', 411)
        count = int(self.headers['Content-Length'])
        if not 0 < count <= MAX_BODY:
            raise Problem('请求体为空或超过 4 MiB', 413)
        return decode(self.rfile.read(count))

    def json_response(self, status, outcome, attachment=None):
        self.send_payload(status, encode(outcome).encode('utf-8'), 'application/json; charset=utf-8', attachment)

    def send_payload(self, status, payload, mime, attachment=None):
        self.send_response(status)
        self.send_header('Content-Type', mime)
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Security-Policy', "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
        if attachment:
            self.send_header('Content-Disposition', f'attachment; filename="{attachment}"')
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def listen(service, port):
    server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    server.service = service
    return server
