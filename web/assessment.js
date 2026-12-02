import { chip, node, number, spanText, stateName } from './elements.js';

const reasons = {
  budget_missing: '滚动窗仍有观测缺口', budget_exhausted: '滚动预算上界已耗尽',
  budget_ambiguous: '跨界计数使预算正负无法证实', budget_outside: '滚动窗没有参与源分钟',
  budget_insufficient: '可确认的请求量未达到最低要求', budget_idle: '滚动窗内没有观测到请求',
  burn_active: '长短窗均达到燃烧阈值', burn_unknown: '长短窗尚不能确认燃烧状态',
};

export function showVerdict(report) {
  const el = document.querySelector('#verdict');
  el.dataset.state = report.gate.state;
  const title = node('div');
  const h = node('h2', stateName[report.gate.state]);
  h.id = 'verdict-title';
  title.append(node('p', '发布判断'), h);
  const detail = report.gate.reasons.length ? node('ul') : node('p', '滚动预算有可证余量，双窗燃烧已清除。');
  for (const reason of report.gate.reasons) detail.append(node('li', reasons[reason] || reason));
  const info = node('div', null, 'ref');
  info.append(node('p', `观测水位 ${report.revision}`), node('p', `结束分钟 ${report.end}`));
  el.replaceChildren(title, detail, info);
}

function displayRange(low, high, unit) {
  if (low == null) return '—';
  if (low === high) return `${number.format(low)} ${unit}`;
  return `${number.format(low)} ～ ${number.format(high)} ${unit}`;
}

export function showWindows(report) {
  const holder = document.querySelector('#windows');
  holder.replaceChildren();
  for (const [key, name] of [['budget', '滚动误差预算'], ['short', '短窗燃烧'], ['long', '长窗燃烧']]) {
    const data = report.windows[key];
    const metric = node('section', null, 'metric sheet');
    const heading = node('header');
    heading.append(node('h3', name), chip(data.state || data.status));
    const scope = key === 'budget' && data.status === 'missing' ? ' · 现有观测' : '';
    const detail = key === 'budget'
      ? displayRange(data.remaining_low, data.remaining_high, '余量')
      : displayRange(data.low, data.high, '×');
    const threshold = key === 'budget'
      ? `目标 ${number.format(report.policy.slo_ppm / 10000)}%`
      : `阈值 ${number.format(report.policy.burn_milli / 1000)}×`;
    metric.append(heading, node('p', detail, 'value'), node('p', `${spanText(data.span)} 分钟 · ${threshold}${scope}`, 'sub'));
    holder.append(metric);
  }
}
