from .errors import Problem
from .intervals import difference


def compare(left, right):
    if left['revision'] >= right['revision']:
        raise Problem('起始观测水位须小于对照水位')
    window = 'budget'
    previous = left['windows'][window]['sources']
    current = right['windows'][window]['sources']
    return {
        'before': left, 'after': right,
        'coverage_changes': {source: {
            'gained': difference([tuple(s) for s in row['covered']],
                                 [tuple(s) for s in previous[source]['covered']]),
            'lost': difference([tuple(s) for s in previous[source]['covered']],
                               [tuple(s) for s in row['covered']]),
        } for source, row in current.items()},
    }
