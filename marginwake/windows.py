from .aggregation import combine
from .coverage import source_evidence
from .errors import Problem


def describe(contract, grouped, end, length):
    if end < length:
        raise Problem('核算结束分钟不足以容纳完整预算窗')
    window = end - length, end
    evidence = {source['id']: source_evidence(contract, source, grouped.get(source['id'], []), window)
                for source in contract['sources']}
    sources = {name: detail.summary() for name, detail in evidence.items()}
    required = sum(row['required_minutes'] for row in sources.values())
    covered = sum(row['covered_minutes'] for row in sources.values())
    counts = combine(evidence.values())
    return {'span': window, 'required_minutes': required, 'covered_minutes': covered,
            'counts': counts.display(), 'sources': sources}, counts
