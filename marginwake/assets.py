from pathlib import Path

from .errors import Problem

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / 'web'
TYPES = {'.html': 'text/html; charset=utf-8', '.css': 'text/css; charset=utf-8',
         '.js': 'text/javascript; charset=utf-8'}


def load(path):
    if path == '/':
        file = WEB / 'index.html'
    elif path.startswith('/ui/') and '/' not in path[4:]:
        file = WEB / path[4:]
    else:
        raise Problem('页面不存在', 404)
    mime = TYPES.get(file.suffix)
    if not mime or not file.is_file():
        raise Problem('页面不存在', 404)
    return file.read_bytes(), mime
