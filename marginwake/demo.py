import json
from pathlib import Path

from .errors import Problem

EXAMPLES = Path(__file__).resolve().parents[1] / 'examples'


def example(name):
    return json.loads((EXAMPLES / f'{name}.json').read_text(encoding='utf-8'))


def load(service):
    contract = example('stonebridge')
    workspace = contract['id']
    rows = next((entry for entry in service.list_workspaces() if entry['id'] == workspace), None)
    if rows is None:
        service.register(contract)
    elif service.details(workspace)['contract'] != contract:
        raise Problem('样例工作区标识已被不同的契约使用', 409)
    service.append(workspace, example('base-readings'))
    service.append(workspace, example('late-readings'))
    from .reservation_story import seed_demo_scenario
    seed_demo_scenario(service)
    return workspace
