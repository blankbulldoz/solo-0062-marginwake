from fractions import Fraction

ONE_MILLION = 1_000_000


def allowance(policy):
    return Fraction(ONE_MILLION - policy['slo_ppm'], ONE_MILLION)


def remaining(counts, policy):
    rate = allowance(policy)
    good, bad = counts.good, counts.bad
    upper_bad = bad + counts.boundary_bad
    upper_good = good + counts.boundary_good
    return rate * (good + upper_bad) - upper_bad, rate * (upper_good + bad) - bad


def measure(counts, policy, required, covered):
    low, high = remaining(counts, policy)
    if required == 0:
        status = 'outside'
    elif covered < required:
        status = 'missing'
    elif counts.total_max == 0:
        status = 'idle'
    elif counts.total_min < policy['min_requests']:
        status = 'insufficient'
    elif high <= 0:
        status = 'exhausted'
    elif low > 0:
        status = 'positive'
    else:
        status = 'ambiguous'
    return {'status': status, 'remaining_low': round(float(low), 4),
            'remaining_high': round(float(high), 4)}
