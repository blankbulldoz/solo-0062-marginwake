from collections.abc import Iterable

Span = tuple[int, int]


def intersection(left: Span, right: Span) -> Span | None:
    start = max(left[0], right[0])
    end = min(left[1], right[1])
    return (start, end) if start < end else None


def union(spans: Iterable[Span]) -> list[Span]:
    merged = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def difference(spans: list[Span], masks: list[Span]) -> list[Span]:
    result = []
    cursor = 0
    for start, end in spans:
        while cursor < len(masks) and masks[cursor][1] <= start:
            cursor += 1
        while cursor < len(masks) and masks[cursor][0] < end:
            left, right = masks[cursor]
            if left > start:
                result.append((start, left))
            start = max(start, right)
            if right >= end:
                break
            cursor += 1
        if start < end:
            result.append((start, end))
    return result


def minutes(spans: Iterable[Span]) -> int:
    return sum(end - start for start, end in spans)
