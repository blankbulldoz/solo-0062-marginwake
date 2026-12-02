from .errors import Problem
from .policy import normalize_policy
from .roster import normalize_sources, spans
from .wire import items, key, label, object_with


def normalize_contract(value):
    object_with(value, 'id title policy sources exemptions', '工作区契约')
    sources = normalize_sources(value['sources'])
    source_ids = {entry['id'] for entry in sources}
    exemptions = []
    ids = set()
    for row in items(value['exemptions'], '维护豁免', 128):
        object_with(row, 'id source span reason', '维护豁免')
        exempt_id = key(row['id'], '豁免编号')
        source = key(row['source'], '采集源标识')
        if exempt_id in ids or source not in source_ids:
            raise Problem('豁免编号须唯一，且采集源须已登记')
        ids.add(exempt_id)
        exemptions.append({'id': exempt_id, 'source': source,
                           'span': spans([row['span']], '豁免区间')[0],
                           'reason': label(row['reason'], '豁免原因')})
    return {
        'id': key(value['id'], '工作区标识'), 'title': label(value['title'], '工作区名称'),
        'policy': normalize_policy(value['policy']), 'sources': sources,
        'exemptions': sorted(exemptions, key=lambda entry: entry['id']),
    }
