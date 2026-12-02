from .errors import Problem
from .wire import integer, object_with


def normalize_policy(row):
    object_with(row, 'slo_ppm budget_window short_window long_window min_requests burn_milli max_gap', '目标契约')
    result = {
        'slo_ppm': integer(row['slo_ppm'], '目标成功率（百万分比）', 1, 999_999),
        'budget_window': integer(row['budget_window'], '预算窗', 2, 43_200),
        'short_window': integer(row['short_window'], '短窗', 1, 43_200),
        'long_window': integer(row['long_window'], '长窗', 2, 43_200),
        'min_requests': integer(row['min_requests'], '最小请求量', 1, 1_000_000_000),
        'burn_milli': integer(row['burn_milli'], '燃烧阈值（千分比）', 1, 1_000_000_000),
        'max_gap': integer(row['max_gap'], '最大可信采样间隔', 1, 43_200),
    }
    if not result['short_window'] < result['long_window'] <= result['budget_window']:
        raise Problem('窗口要求为短窗小于长窗，长窗不大于预算窗')
    return result
