import { node, number, row, spanText } from './elements.js';

function coverageStrip(coverage, window) {
  const canvas = node('canvas');
  canvas.width = 1200;
  canvas.height = 24;
  const context = canvas.getContext('2d');
  const start = window[0];
  const scale = canvas.width / (window[1] - start);
  context.fillStyle = '#e7ece6';
  context.fillRect(0, 0, canvas.width, canvas.height);
  const descriptions = [];
  for (const [kind, color, text] of [['missing', '#c98745', '缺测'], ['exempt', '#a1b9c4', '豁免'], ['covered', '#448d75', '覆盖']]) {
    context.fillStyle = color;
    const spans = coverage[kind];
    for (const [left, right] of spans) context.fillRect((left - start) * scale, 0, (right - left) * scale, canvas.height);
    if (spans.length) descriptions.push(`${text} ${spans.map(spanText).join('、')}`);
  }
  const description = descriptions.join('；') || '无参与区间';
  canvas.setAttribute('role', 'img');
  canvas.setAttribute('aria-label', description);
  canvas.title = description;
  return canvas;
}

export function showCoverage(report, contract, openTrace) {
  const window = report.windows.budget;
  document.querySelector('#coverage-caption').textContent = `${spanText(window.span)} 分钟 · 覆盖 ${window.covered_minutes} / ${window.required_minutes} 源分钟`;
  const rows = document.querySelector('#coverage-rows');
  rows.replaceChildren();
  for (const source of contract.sources) {
    const coverage = window.sources[source.id];
    const item = node('div', null, 'source-row');
    const button = node('button', source.label, 'source-name');
    button.type = 'button';
    button.dataset.source = source.id;
    button.setAttribute('aria-expanded', 'false');
    button.setAttribute('aria-controls', 'trace');
    button.addEventListener('click', () => openTrace(source.id, button));
    const caption = coverage.required_minutes
      ? `${coverage.covered_minutes} / ${coverage.required_minutes} 源分钟`
      : '无参与分钟';
    item.append(button, coverageStrip(coverage, window.span), node('output', caption));
    rows.append(item);
  }
}

const segmentNames = { exact: '全段归属', boundary: '跨界归属未定', epoch: '跨进程代次', gap: '跨度超限' };

export function showTrace(detail) {
  const trace = document.querySelector('#trace');
  trace.hidden = false;
  trace.replaceChildren(node('h3', `${detail.source.label} · 差量证据`));
  const exemptions = detail.exemptions.map(item => `${spanText(item.span)} ${item.reason}`);
  const missing = detail.coverage.missing.map(spanText);
  trace.append(node('p', `观测水位 ${detail.revision} · 缺测 ${missing.join('、') || '无'}`));
  if (exemptions.length) trace.append(node('p', `维护豁免 ${exemptions.join('；')}`));
  if (!detail.segments.length) {
    trace.append(node('p', '当前窗口没有与参与时段相交的相邻观测。'));
    return;
  }
  const viewport = node('div', null, 'table-scroll');
  viewport.tabIndex = 0;
  const table = node('table');
  const header = node('thead');
  header.append(row('th', ['观测区间', '参与区间', '归属', '好请求差量', '坏请求差量']));
  const body = node('tbody');
  for (const segment of detail.segments) body.append(row('td', [
    spanText(segment.span), segment.eligible.map(spanText).join('、'), segmentNames[segment.kind],
    segment.good == null ? '—' : number.format(segment.good), segment.bad == null ? '—' : number.format(segment.bad),
  ]));
  table.append(header, body);
  viewport.append(table);
  trace.append(viewport);
}
