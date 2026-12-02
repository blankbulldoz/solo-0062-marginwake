from .coverage import source_evidence
from .errors import Problem
from .series import by_source


def explain(contract, readings, revision, end, source_id):
    sources = {source['id']: source for source in contract['sources']}
    if source_id not in sources:
        raise Problem('采集源不存在', 404)
    span = end - contract['policy']['budget_window'], end
    evidence = source_evidence(contract, sources[source_id], by_source(readings).get(source_id, []), span)
    return {'source': sources[source_id], 'revision': revision, 'span': span,
            'coverage': evidence.summary(), 'segments': evidence.contributions,
            'exemptions': [x for x in contract['exemptions']
                           if x['source'] == source_id and x['span'][0] < end and x['span'][1] > span[0]]}
