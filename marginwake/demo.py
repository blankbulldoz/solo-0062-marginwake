import json
from pathlib import Path

from .errors import Problem

EXAMPLES = Path(__file__).resolve().parents[1] / 'examples'

JOURNEY_WORKSPACES = (
    ('overlap', 'lantern-overlap-notes'),
    ('exclusive', 'lantern-exclusive-notes'),
)


def example(name):
    return json.loads((EXAMPLES / f'{name}.json').read_text(encoding='utf-8'))


def _register_if_absent(service, contract):
    workspace = contract['id']
    rows = next((entry for entry in service.list_workspaces() if entry['id'] == workspace), None)
    if rows is None:
        service.register(contract)
    elif service.details(workspace)['contract'] != contract:
        raise Problem('样例工作区标识已被不同的契约使用', 409)
    return workspace


def load(service):
    workspace = _register_if_absent(service, example('stonebridge'))
    service.append(workspace, example('base-readings'))
    service.append(workspace, example('late-readings'))
    contract = example('lantern-contract')
    readings = example('lantern-readings')
    for suffix, notes_name in JOURNEY_WORKSPACES:
        variant = json.loads(json.dumps(contract, ensure_ascii=False))
        variant['id'] = f'lantern-{suffix}'
        variant['title'] = f"裕刻旅程 · {suffix}"
        target = _register_if_absent(service, variant)
        service.append(target, readings)
        service.journey_notes(target, example(notes_name))
    return workspace
