from dataclasses import dataclass
from itertools import pairwise

from .intervals import Span


@dataclass(frozen=True)
class Segment:
    span: Span
    kind: str
    good: int | None
    bad: int | None


def deltas(points, max_gap):
    for left, right in pairwise(points):
        span = left.tick, right.tick
        if left.epoch != right.epoch:
            yield Segment(span, 'epoch', None, None)
        elif right.tick - left.tick > max_gap:
            yield Segment(span, 'gap', None, None)
        else:
            yield Segment(span, 'observed', right.good - left.good, right.bad - left.bad)
