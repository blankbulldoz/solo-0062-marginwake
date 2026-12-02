from collections import defaultdict
from itertools import pairwise

from .errors import Problem


def by_source(readings):
    series = defaultdict(list)
    for reading in readings:
        series[reading.source].append(reading)
    return {source: sorted(points, key=lambda point: point.tick) for source, points in series.items()}


def validate_sequence(points):
    seen = {points[0].epoch} if points else set()
    for left, right in pairwise(points):
        if left.epoch != right.epoch:
            if right.epoch in seen:
                raise Problem(f'代次在结束后再次出现：{right.source} @ {right.tick}', 409)
            seen.add(right.epoch)
        elif right.good < left.good or right.bad < left.bad:
            raise Problem(f'同代累计好请求或坏请求倒退：{right.source} @ {right.tick}', 409)


def merge_batch(existing, proposed):
    current = {(entry.source, entry.tick): entry for entry in existing}
    added = []
    for identity, reading in proposed.items():
        if identity in current:
            if current[identity] != reading:
                raise Problem(f'观测与现有采集点冲突：{reading.source} @ {reading.tick}', 409)
        else:
            current[identity] = reading
            added.append(reading)
    touched = {reading.source for reading in added}
    for source, points in by_source(current.values()).items():
        if source in touched:
            validate_sequence(points)
    return added
