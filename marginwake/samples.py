from dataclasses import dataclass

from .errors import Problem
from .wire import integer, items, key, object_with

MAX_COUNTER = 100_000_000_000


@dataclass(frozen=True)
class Reading:
    source: str
    tick: int
    epoch: str
    total: int
    bad: int

    @property
    def good(self):
        return self.total - self.bad


def parse_batch(payload, known_sources):
    object_with(payload, 'samples', '观测批次')
    seen = {}
    for row in items(payload['samples'], '累计观测样本', 2_048, 1):
        object_with(row, 'source tick epoch total bad', '观测样本')
        source = key(row['source'], '采集源标识')
        if source not in known_sources:
            raise Problem(f'采集源未登记：{source}')
        total = integer(row['total'], '累计请求', 0, MAX_COUNTER)
        reading = Reading(source, integer(row['tick'], '观测分钟'),
                          key(row['epoch'], '进程代次'), total,
                          integer(row['bad'], '累计坏请求', 0, total))
        identity = source, reading.tick
        if identity in seen and seen[identity] != reading:
            raise Problem(f'批次内同一采集点有不同的计数：{source} @ {reading.tick}', 409)
        seen[identity] = reading
    return seen
