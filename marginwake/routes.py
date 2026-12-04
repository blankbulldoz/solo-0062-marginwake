import re
from urllib.parse import parse_qs

from .errors import Problem

PREFIX = '/api/margin/v1'
WORKSPACES = PREFIX + '/workspaces'
ENTRY = re.compile(r'/([A-Za-z0-9][A-Za-z0-9_-]{0,63})(?:/(.*))?\Z')
DIGEST = re.compile(r'[0-9a-f]{64}\Z')


def query_values(query, required, optional=()):
    values = parse_qs(query, keep_blank_values=True, max_num_fields=12)
    if not set(required) <= set(values) <= set(required) | set(optional):
        raise Problem('查询字段缺失或无法识别')
    result = {}
    for name, entries in values.items():
        entry = entries[0]
        if len(entries) != 1 or not re.fullmatch(r'[0-9]{1,8}', entry):
            raise Problem(f'查询字段须为非负整数：{name}')
        result[name] = int(entry)
    return result


def handle_route(service, method, path, query, body=None):
    if path == WORKSPACES:
        if method == 'GET':
            return service.list_workspaces(), 200, None
        if method == 'POST':
            return service.register(body), 201, None
    suffix = path[len(WORKSPACES):] if path.startswith(WORKSPACES) else ''
    match = ENTRY.fullmatch(suffix)
    if not match:
        raise Problem('入口不存在', 404)
    workspace, action = match.groups()
    if method == 'POST':
        if action == 'samples':
            return service.append(workspace, body), 200, None
        if action == 'evidence':
            return service.seal(workspace, body), 201, None
        if action == 'verify':
            return service.verify(workspace, body), 200, None
    if method == 'GET':
        if action is None:
            return service.details(workspace), 200, None
        if action == 'assessment':
            return service.assessment(workspace, **query_values(query, ('end',), ('revision',))), 200, None
        if action == 'contrast':
            return service.contrast(workspace, **query_values(query, ('end', 'origin', 'target'))), 200, None
        if action == 'burn-history':
            params = query_values(query, ('start', 'end'), ('revision', 'trigger', 'recover'))
            return service.burn_history(
                workspace, params['start'], params['end'],
                params.get('trigger', 3), params.get('recover', 3), params.get('revision')), 200, None
        if action and action.startswith('trace/'):
            params = query_values(query, ('end',), ('revision',))
            return service.explain(workspace, source=action.removeprefix('trace/'), **params), 200, None
        if action and action.startswith('evidence/'):
            identity = action.removeprefix('evidence/')
            if DIGEST.fullmatch(identity):
                packet = service.download(workspace, identity)
                return packet, 200, f'marginwake-{identity}.json'
    raise Problem('入口不存在', 404)
