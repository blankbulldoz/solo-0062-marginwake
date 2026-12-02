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
