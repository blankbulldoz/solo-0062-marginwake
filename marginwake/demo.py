import json
from pathlib import Path

from .errors import Problem

EXAMPLES = Path(__file__).resolve().parents[1] / 'examples'
WORKSPACES = (
    ('stonebridge', 'base-readings', 'late-readings'),
    ('ferry', 'ferry-base-readings', 'ferry-late-readings'),
)


def example(name):
    return json.loads((EXAMPLES / f'{name}.json').read_text(encoding='utf-8'))


def load(service):
    for contract_name, base, late in WORKSPACES:
        contract = example(contract_name)
        workspace = contract['id']
        rows = next((entry for entry in service.list_workspaces() if entry['id'] == workspace), None)
        if rows is None:
            service.register(contract)
        elif service.details(workspace)['contract'] != contract:
            raise Problem('样例工作区标识已被不同的契约使用', 409)
        service.append(workspace, example(base))
        service.append(workspace, example(late))
    return WORKSPACES[0][0]
