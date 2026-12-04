import { node, number, spanText, chip } from './elements.js';

const kindName = {
  local: '局部失败累计', union_floor: '并集下界', exclusive: '互斥分支',
  shared: '共同请求收紧下界', shared_floor: '共同请求登记', entry: '入口请求',
  bypass: '合法绕行', entry_bypass: '旁路收紧上界', venn: 'Venn 区域联立',
};

const budgetName = {
  breach: '可证超限', within: '可证达标', undecided: '归属未决',
  contradictory: '输入矛盾', no_entry: '缺入口总量',
};

function rangeText(low, high) {
  if (low === high) return number.format(low);
  return `${number.format(low)} ～ ${number.format(high)}`;
}

function evidenceRow(item) {
  const label = kindName[item.kind] || item.kind;
  const target = item.note ? `（约束 ${item.note}）` : '';
  return node('li', `${label}${target}：${item.text}`);
}

function watchRow(item) {
  return node('li', item.text);
}

export function showJourney(report) {
  const section = document.querySelector('#journey');
  const journey = report.journey;
  if (!journey) {
    section.hidden = true;
    return;
  }
  section.hidden = false;
  document.querySelector('#journey-caption').textContent =
    `旅程窗 ${spanText(journey.window)} 分钟 · 观测水位 ${journey.revision}`;
  const body = document.querySelector('#journey-body');
  body.replaceChildren();

  const failed = journey.failed_journeys;
  const head = node('div', null, 'journey-head');
  const rangeCard = node('div', null, 'journey-range');
  rangeCard.append(node('p', '端到端失败旅程'), node('strong', rangeText(failed.low, failed.high)),
                   node('p', `朴素上界 ${number.format(failed.naive_high)}`));
  const budget = node('div', null, 'journey-budget');
  const statusChip = chip(journey.budget.status);
  statusChip.textContent = budgetName[journey.budget.status] || journey.budget.status;
  budget.append(node('p', '旅程预算结论'), statusChip);
  if (journey.budget.allowed_low != null) {
    budget.append(node('p', `容许失败 ${rangeText(journey.budget.allowed_low, journey.budget.allowed_high)}`,
                       'journey-sub'));
  }
  head.append(rangeCard, budget);
  body.append(head);

  if (failed.contradictory) {
    const conflict = node('div', null, 'journey-conflict');
    conflict.append(node('h3', '输入互相矛盾'));
    const list = node('ul');
    for (const item of journey.conflicts) list.append(node('li', item.text));
    conflict.append(list);
    body.append(conflict);
  }

  const positions = node('div', null, 'journey-positions');
  positions.append(node('h3', '各位置源证据'));
  const table = node('table');
  const header = node('thead');
  header.append(node('tr'));
  for (const cell of ['位置', '局部失败区间', '完全归属', '跨界未归属', '状态']) {
    header.lastChild.append(node('th', cell));
  }
  const tbody = node('tbody');
  for (const [id, detail] of Object.entries(journey.positions)) {
    const tr = node('tr');
    tr.append(node('td', id));
    tr.append(node('td', rangeText(detail.fail_low, detail.fail_high)));
    tr.append(node('td', number.format(detail.exact_bad)));
    tr.append(node('td', number.format(detail.boundary_bad)));
    tr.append(node('td', detail.crossed_window_boundary ? '增量跨窗口边界' : '窗内归属完整'));
    tbody.append(tr);
  }
  table.append(header, tbody);
  positions.append(table);
  body.append(positions);

  const why = node('div', null, 'journey-why');
  why.append(node('h3', '界从哪里来'));
  const evidence = node('ul');
  for (const item of journey.bound_evidence) evidence.append(evidenceRow(item));
  why.append(evidence);
  body.append(why);

  if (journey.watch.length) {
    const watch = node('div', null, 'journey-watch');
    watch.append(node('h3', '去哪里补观测'));
    const list = node('ul');
    for (const item of journey.watch) list.append(watchRow(item));
    watch.append(list);
    body.append(watch);
  }
}
