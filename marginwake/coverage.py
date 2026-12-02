from bisect import bisect_right
from dataclasses import dataclass

from .intervals import difference, intersection, minutes, union
from .roster import participation
from .segments import deltas


@dataclass(frozen=True)
class SourceEvidence:
    roster: list
    eligible: list
    exempt: list
    covered: list
    missing: list
    contributions: list

    def summary(self):
        return {
            'required_minutes': minutes(self.eligible), 'covered_minutes': minutes(self.covered),
            'exempt_minutes': minutes(self.exempt), 'roster': self.roster, 'eligible': self.eligible,
            'covered': self.covered, 'missing': self.missing, 'exempt': self.exempt,
        }


def source_evidence(contract, source, points, window):
    roster, eligible, exempt = participation(contract, source, window)
    ends = [span[1] for span in eligible]
    covered = []
    contributions = []
    for segment in deltas(points, contract['policy']['max_gap']):
        start, end = segment.span
        if start >= window[1]:
            break
        if end <= window[0]:
            continue
        parts = []
        for index in range(bisect_right(ends, start), len(eligible)):
            slot = eligible[index]
            if slot[0] >= end:
                break
            parts.append(intersection(segment.span, slot))
        if not parts:
            continue
        kind = segment.kind
        if kind == 'observed':
            covered.extend(parts)
            kind = 'exact' if minutes(parts) == end - start else 'boundary'
        contributions.append({'span': segment.span, 'eligible': parts, 'kind': kind,
                              'good': segment.good, 'bad': segment.bad})
    covered = union(covered)
    return SourceEvidence(roster, eligible, exempt, covered, difference(eligible, covered), contributions)
