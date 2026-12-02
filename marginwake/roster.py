from .errors import Problem
from .intervals import difference, intersection, union
from .wire import integer, items, key, label, object_with


def spans(rows, context, *, reject_overlap=False, minimum=0):
    result = []
    for row in items(rows, context, 128, minimum):
        start, end = items(row, context, 2, 2)
        result.append((integer(start, f'{context}起点'), integer(end, f'{context}终点', 1)))
    result.sort()
    if any(start >= end for start, end in result):
        raise Problem(f'{context}的起点须早于终点')
    if reject_overlap and any(a[1] > b[0] for a, b in zip(result, result[1:])):
        raise Problem(f'同一采集源的{context}不得重叠')
    return [list(span) for span in result]


def normalize_sources(rows):
    sources = {}
    for row in items(rows, '采集源名册', 32, 1):
        object_with(row, 'id label roster', '采集源')
        source_id = key(row['id'], '采集源标识')
        if source_id in sources:
            raise Problem(f'采集源标识重复：{source_id}')
        sources[source_id] = {
            'id': source_id, 'label': label(row['label'], '采集源名称'),
            'roster': spans(row['roster'], '参与区间', reject_overlap=True, minimum=1),
        }
    return [sources[source_id] for source_id in sorted(sources)]


def participation(contract, source, window):
    roster = union(part for slot in source['roster'] if (part := intersection(slot, window)))
    masks = [tuple(entry['span']) for entry in contract['exemptions'] if entry['source'] == source['id']]
    masks = union(masks)
    eligible = difference(roster, masks)
    return roster, eligible, difference(roster, eligible)
