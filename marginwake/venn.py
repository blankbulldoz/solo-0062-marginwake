"""失败并集的紧上界：Venn 区域上的精确有理线性规划。

位置数量有契约上限（采集源名册 ≤ 32），非空 Venn 区域至多 2^P−1 个，规模可控。
决策变量是每个 Venn 区域（一组共同失败的位置）里的请求数，约束全部为 0/1 关联：

- 每个位置覆盖到的区域之和落在它的局部失败区间 [l_p, h_p]；
- 互斥分支内位置不共属一个区域，含组内多个位置的区域被禁用；
- 共同请求约束限制“同时覆盖整组位置”的区域之和；
- 入口扣除旁路后给出经过位置的请求总量上界。

实现采用两阶段原始单纯形：所有约束写成 a·x ≤ b 并对负右端整行取反；取反行
引入人工变量，阶段一把人工变量赶出基，阶段二最大化区域之和。全程用标准库
Fraction 精确计算，目标行与约束行统一转轴。结果向下取整得到整数可行上界；无
可行解时抛 Infeasible。
"""
import math
from fractions import Fraction


class Infeasible(Exception):
    pass


def _band(allowed, membership, low, high):
    upper = [Fraction(1) if (mask & membership) == membership else Fraction(0) for mask in allowed]
    return (upper, Fraction(high)), ([-value for value in upper], Fraction(-low))


def _build(allowed, ranges, index, exclusive_groups, shared_notes, entry_room):
    rows = []
    for position, (low, high) in ranges.items():
        rows.extend(_band(allowed, 1 << index[position], low, high))
    for group, low, high in shared_notes:
        bits = 0
        for position in group:
            bits |= 1 << index[position]
        # 共同经过者只落在同时覆盖整组位置的 Venn 区域，要求掩码包含全部位。
        rows.extend(_band(allowed, bits, low, high))
    if entry_room is not None:
        rows.append(([Fraction(1)] * len(allowed), Fraction(entry_room)))
    return rows


def _maximize(n_vars, rows):
    n_rows = len(rows)
    # 列：原变量 | 松弛 | 人工 | 右端。
    width = n_vars + 2 * n_rows + 1
    table = [[Fraction(0)] * width for _ in range(1 + n_rows)]
    artificial = []  # 人工变量列下标
    for r, (coefficients, bound) in enumerate(rows):
        row = r + 1
        for j, value in enumerate(coefficients):
            table[row][j] = value
        table[row][n_vars + r] = Fraction(1)
        table[row][-1] = bound
        if bound < 0:
            table[row] = [-value for value in table[row]]
            art_col = n_vars + n_rows + r
            table[row][art_col] = Fraction(1)
            artificial.append((row, art_col))

    def pivot(leave, enter):
        pivot_value = table[leave][enter]
        table[leave] = [value / pivot_value for value in table[leave]]
        for r in range(len(table)):
            if r == leave:
                continue
            factor = table[r][enter]
            if factor:
                table[r] = [a - factor * b for a, b in zip(table[r], table[leave])]

    def is_basic(row, col):
        return table[row][col] != 0 and all(
            q == row or table[q][col] == 0 for q in range(1, n_rows + 1))

    def simplex(objective_row, enter_limit):
        while True:
            enter = next((j for j in range(enter_limit) if table[objective_row][j] < 0), None)
            if enter is None:
                return
            ratios = []
            for r in range(objective_row + 1, len(table)):
                if table[r][enter] > 0:
                    ratios.append((table[r][-1] / table[r][enter], r))
            if not ratios:
                raise Infeasible('失败并集上界无界，约束缺少入口总量')
            pivot(min(ratios)[1], enter)

    if artificial:
        # 阶段一目标行：最小化人工变量之和，初始为各人工行求和后取负消元。
        phase_one = 0
        for row, _ in artificial:
            for j in range(width):
                table[phase_one][j] -= table[row][j]
        # 人工变量列不得作为入基变量，否则会掩盖不可行性。
        simplex(phase_one, n_vars + n_rows)
        if table[phase_one][-1] != 0:
            raise Infeasible('旅程约束没有可行的请求分配')
        # 退化情形下人工变量可能仍以 0 值留在基里，逐行换入该行任一非人工、
        # 非负松弛的合法列，恢复阶段二的合法初始基。
        art_cols = {col for _, col in artificial}
        for row, art_col in artificial:
            if not is_basic(row, art_col):
                continue
            replacement = next((j for j in range(n_vars + n_rows)
                                if j not in art_cols and table[row][j] != 0), None)
            if replacement is None:
                raise Infeasible('旅程约束没有可行的请求分配')
            pivot(row, replacement)

    # 阶段二目标行：z − Σ原变量 = 0，右端累计最优 z。
    table[0] = [Fraction(-1)] * n_vars + [Fraction(0)] * (2 * n_rows + 1)
    simplex(0, n_vars + n_rows)
    return table[0][-1]


def union_upper(ranges, exclusive_groups, shared_notes, entry_room):
    """返回失败并集的有理上界；约束不可行时抛 Infeasible。"""
    positions = list(ranges)
    index = {position: i for i, position in enumerate(positions)}
    n = len(positions)
    allowed = []
    for mask in range(1, 1 << n):
        members = tuple(positions[i] for i in range(n) if mask >> i & 1)
        forbidden = any(all(member in group for member in members) and len(members) > 1
                        for group in exclusive_groups)
        if not forbidden:
            allowed.append(mask)
    rows = _build(allowed, ranges, index, exclusive_groups, shared_notes, entry_room)
    return _maximize(len(allowed), rows)


def integer_upper(ranges, exclusive_groups, shared_notes, entry_room):
    value = union_upper(ranges, exclusive_groups, shared_notes, entry_room)
    return math.floor(value + Fraction(1, 10**9))
