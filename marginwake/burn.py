from fractions import Fraction

from .budget import allowance


def measure(counts, policy, required, covered):
    if required == 0 or covered < required or counts.total_min < policy['min_requests']:
        return {'state': 'unknown', 'low': None, 'high': None}
    cap = allowance(policy)
    max_good = counts.good + counts.boundary_good
    max_bad = counts.bad + counts.boundary_bad
    low = Fraction(counts.bad, max_good + counts.bad) / cap
    high = Fraction(max_bad, counts.good + max_bad) / cap
    threshold = Fraction(policy['burn_milli'], 1000)
    state = 'over' if low >= threshold else 'under' if high < threshold else 'unknown'
    return {'state': state, 'low': round(float(low), 4), 'high': round(float(high), 4)}


def agreement(short, long):
    states = short['state'], long['state']
    if states == ('over', 'over'):
        return 'active'
    if 'under' in states:
        return 'clear'
    return 'unknown'
