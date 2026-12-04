import { workspacePath } from './client.js';
import { chip, node, spanText, stateName } from './elements.js';

export function showContrast(result, sources) {
  const section = document.querySelector('#contrast-result');
  section.className = 'outcomes';
  const title = node('p', `${result.before.revision} → ${result.after.revision}　`);
  title.append(chip(result.before.gate.state), document.createTextNode(' → '), chip(result.after.gate.state));
  section.replaceChildren(title);
  for (const [id, detail] of Object.entries(result.coverage_changes)) {
    const name = sources.find(source => source.id === id)?.label || id;
    if (detail.gained.length) section.append(node('p', `${name}补齐 ${detail.gained.map(spanText).join('、')}`));
    if (detail.lost.length) section.append(node('p', `${name}新增缺口 ${detail.lost.map(spanText).join('、')}`));
  }
  if (section.children.length === 1) section.append(node('p', '源分钟覆盖无变化。'));
}

const CELLS = ['base', 'observation', 'caliber', 'both'];
const facetKind = {
  none: '无变化', observation: '观测单独', caliber: '豁免单独',
  joint: '共同才现', either: '任一即可', mixed: '复合',
};

function facetRow(facet, format) {
  const tr = node('tr');
  tr.append(node('td', facet.label));
  for (const key of CELLS) tr.append(node('td', format(facet.values[key])));
  const tag = node('span', facetKind[facet.kind], 'kind');
  tag.dataset.kind = facet.kind;
  const cell = node('td');
  cell.append(tag);
  tr.append(cell);
  return tr;
}

export function showCross(result, workspace) {
  const section = document.querySelector('#cross-result');
  section.className = 'outcomes';
  const head = node('p', null, 'cross-head');
  head.append(node('strong', `水位 ${result.origin} → ${result.target} × 口径 ${result.origin_caliber} → ${result.target_caliber}`));
  if (result.draft) head.append(node('span', '预演草案 · 尚未确认', 'draft-flag'));
  const grid = node('div', null, 'cell-grid');
  for (const key of CELLS) {
    const report = result.cells[key];
    const revision = key === 'base' || key === 'caliber' ? result.origin : result.target;
    const caliber = key === 'base' || key === 'observation' ? result.origin_caliber : result.target_caliber;
    const cell = node('div', null, 'cross-cell');
    cell.dataset.state = report.gate.state;
    cell.append(node('p', `水位 ${revision} · 口径 ${caliber}`, 'cell-tag'), chip(report.gate.state),
                node('p', `预算${stateName[report.windows.budget.status]} · 燃烧${stateName[report.burn]}`, 'cell-sub'));
    grid.append(cell);
  }
  const viewport = node('div', null, 'table-scroll');
  const table = node('table');
  const header = node('thead');
  const columns = ['对照项'];
  for (const key of CELLS) {
    const revision = key === 'base' || key === 'caliber' ? result.origin : result.target;
    const caliber = key === 'base' || key === 'observation' ? result.origin_caliber : result.target_caliber;
    columns.push(`水位${revision}·口径${caliber}`);
  }
  columns.push('归因');
  const headRow = node('tr');
  headRow.append(...columns.map(text => node('th', text)));
  header.append(headRow);
  const body = node('tbody');
  for (const facet of result.facets) {
    const format = facet.unit === 'state' ? value => stateName[value] : value => `${value} 分钟`;
    body.append(facetRow(facet, format));
  }
  table.append(header, body);
  viewport.append(table);
  section.replaceChildren(head, grid, viewport);
  for (const note of result.notes) section.append(node('p', note, 'cross-note'));
  if (result.evidence.length) {
    section.append(node('h3', '本分钟已封存凭证'));
    const list = node('ul', null, 'evidence-list');
    for (const item of result.evidence) {
      const entry = node('li');
      const label = node('strong', `${item.change_ref} · 水位 ${item.revision} · 口径 ${item.caliber}`);
      label.title = label.textContent;
      const link = node('a', '下载凭证');
      link.href = workspacePath(workspace, `evidence/${item.id}`);
      link.setAttribute('aria-label', `下载 ${item.change_ref} 的发布凭证`);
      entry.append(label, link);
      list.append(entry);
    }
    section.append(list);
  }
}

export function showEvidence(items, workspace) {
  const target = document.querySelector('#evidence-list');
  target.replaceChildren();
  if (!items.length) return;
  const list = node('ul', null, 'evidence-list');
  for (const item of items) {
    const entry = node('li');
    const label = node('strong', `${item.change_ref} · 分钟 ${item.end_tick} · 水位 ${item.revision} · 口径 ${item.caliber ?? 0}`);
    label.title = label.textContent;
    const link = node('a', '下载凭证');
    link.href = workspacePath(workspace, `evidence/${item.id}`);
    link.setAttribute('aria-label', `下载 ${item.change_ref} 的发布凭证`);
    entry.append(label, link);
    list.append(entry);
  }
  target.append(list);
}
