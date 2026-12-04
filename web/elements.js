export function node(tag, text, className) {
  const result = document.createElement(tag);
  if (text != null) result.textContent = text;
  if (className) result.className = className;
  return result;
}

export const number = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 4 });
export const stateName = {
  allow: '可放行', hold: '应退回', review: '待核证', positive: '有余量', exhausted: '已耗尽',
  ambiguous: '归属未决', missing: '覆盖不足', idle: '无请求', outside: '无参与时段', insufficient: '请求量不足',
  under: '低于阈值', over: '达到阈值', unknown: '证据未决', active: '燃烧活跃', clear: '燃烧已清除',
  held: '预占中', consumed: '已消耗', released: '已撤回', rejected: '未占齐',
  trusted: '余量可信', pending: '待核', quota_exceeded: '额度不足',
  target_pending: '目标待核', target_exhausted: '目标额度不足', unknown_target: '目标未登记',
  change_ref_conflict: '变更号冲突', change_not_found: '变更不存在', change_not_held: '无预占可结算',
  already_consumed: '已消耗不可撤', already_released: '已撤回不可确认',
};

export function spanText([start, end]) { return `[${start}, ${end})`; }

export function chip(state) {
  const result = node('span', stateName[state], 'chip');
  result.dataset.state = state;
  return result;
}

export function row(tag, cells) {
  const tr = node('tr');
  for (const value of cells) tr.append(node(tag, value));
  return tr;
}
