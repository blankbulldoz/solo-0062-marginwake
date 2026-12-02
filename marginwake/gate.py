def verdict(budget_status, burn_state):
    reasons = []
    if budget_status != 'positive':
        reasons.append(f'budget_{budget_status}')
    if burn_state != 'clear':
        reasons.append(f'burn_{burn_state}')
    if budget_status == 'exhausted' or burn_state == 'active':
        state = 'hold'
    elif not reasons:
        state = 'allow'
    else:
        state = 'review'
    return {'state': state, 'reasons': reasons}
