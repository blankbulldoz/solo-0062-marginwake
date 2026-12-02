from . import budget, burn
from .gate import verdict
from .series import by_source
from .windows import describe

REPORT_VERSION = 1


def compute(contract, readings, revision, end):
    policy = contract['policy']
    grouped = by_source(readings)
    names = ('budget', 'short', 'long')
    windows = {}
    for name in names:
        view, counts = describe(contract, grouped, end, policy[f'{name}_window'])
        required = view['required_minutes']
        covered = view['covered_minutes']
        metric = budget.measure if name == 'budget' else burn.measure
        view.update(metric(counts, policy, required, covered))
        windows[name] = view
    burn_state = burn.agreement(windows['short'], windows['long'])
    return {'version': REPORT_VERSION, 'workspace': contract['id'], 'revision': revision, 'end': end,
            'policy': policy, 'windows': windows, 'burn': burn_state,
            'gate': verdict(windows['budget']['status'], burn_state)}
