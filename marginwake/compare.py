from .coverage import source_evidence
from .errors import Problem
from .intervals import difference, intersection
from .series import by_source

CELLS = ('base', 'observation', 'caliber', 'both')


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


def classify(a, b, c, d):
    if a == b == c == d:
        return 'none'
    if a == c and b == d:
        return 'observation'
    if a == b and c == d:
        return 'caliber'
    if a == b and a == c:
        return 'joint'
    if a != b and a != c and b == c:
        return 'either'
    return 'mixed'


def facet(identifier, label, unit, cells, pick):
    values = {name: pick(cells[name]) for name in CELLS}
    return {'id': identifier, 'label': label, 'unit': unit, 'values': values,
            'kind': classify(*(values[name] for name in CELLS))}


def exemption_cuts(view, grouped, end, length):
    window = end - length, end
    result = {}
    for source in view['sources']:
        evidence = source_evidence(view, source, grouped.get(source['id'], []), window)
        masks = [tuple(entry['span']) for entry in view['exemptions'] if entry['source'] == source['id']]
        spans = []
        for row in evidence.contributions:
            if row['kind'] != 'boundary':
                continue
            inside = intersection(tuple(row['span']), window)
            uncovered = difference([inside], [tuple(part) for part in row['eligible']]) if inside else []
            if any(intersection(gap, mask) for gap in uncovered for mask in masks):
                spans.append(row['span'])
        result[source['id']] = spans
    return result


def cross(cells, sources, views, readings, meta, evidence):
    budget = lambda report: report['windows']['budget']
    facets = [
        facet('gate', '准入判断', 'state', cells, lambda report: report['gate']['state']),
        facet('budget', '滚动预算', 'state', cells, lambda report: budget(report)['status']),
        facet('burn', '双窗燃烧', 'state', cells, lambda report: report['burn']),
    ]
    for source in sources:
        source_id = source['id']
        facets.append(facet(f'required:{source_id}', f"{source['label']}·应参与", 'minutes', cells,
                            lambda report, name=source_id: budget(report)['sources'][name]['required_minutes']))
        facets.append(facet(f'covered:{source_id}', f"{source['label']}·已覆盖", 'minutes', cells,
                            lambda report, name=source_id: budget(report)['sources'][name]['covered_minutes']))
    tag = '草案' if meta.get('draft') else f"口径 {meta['target_caliber']}"
    notes = []
    for source in sources:
        source_id = source['id']
        before = budget(cells['base'])['sources'][source_id]['required_minutes']
        after = budget(cells['caliber'])['sources'][source_id]['required_minutes']
        if before > 0 and after == 0:
            notes.append(f"{tag}下{source['label']}在预算窗参与量归零：该源观测与计数不再参与核算，预算分母随之减少。")
        elif before == 0 and after > 0:
            notes.append(f"{tag}恢复{source['label']}在预算窗的参与量，其观测与计数重新参与核算。")
    for label_text, cell in ((f"口径 {meta['origin_caliber']}", 'base'), (tag, 'caliber')):
        if budget(cells[cell])['required_minutes'] == 0:
            notes.append(f"{label_text}下预算窗没有任何参与源分钟，预算状态为「无参与时段」。")
    grouped = by_source(readings)
    length = cells['base']['policy']['budget_window']
    before_cuts = exemption_cuts(views[0], grouped, meta['end'], length)
    after_cuts = exemption_cuts(views[1], grouped, meta['end'], length)
    labels = {source['id']: source['label'] for source in sources}
    for source_id, label in labels.items():
        for span in after_cuts[source_id]:
            if span not in before_cuts[source_id]:
                notes.append(f"{tag}的豁免将{label}的可信差量 [{span[0]}, {span[1]}) 切开："
                             '整段好、坏请求改为按边界计入（最多一次），不再全段归属。')
        for span in before_cuts[source_id]:
            if span not in after_cuts[source_id]:
                notes.append(f"{tag}不再切开{label}的差量 [{span[0]}, {span[1]})，恢复全段归属。")
    if evidence:
        refs = '、'.join(item['change_ref'] for item in evidence[:3])
        suffix = ' 等' if len(evidence) > 3 else ''
        notes.append(f"本结束分钟已封存 {len(evidence)} 份凭证（{refs}{suffix}）：修订确认后，"
                     '旧凭证仍按签发当时的维护口径与观测水位复算，本对照与后续核算不回写其内容。')
    return {**meta, 'cells': cells, 'facets': facets, 'notes': notes, 'evidence': evidence}
