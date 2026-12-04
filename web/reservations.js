import { request, workspacePath } from './client.js';
import { chip, node, number, stateName } from './elements.js';

let getWorkspace = () => '';
let ledger = null;
let busy = false;

const panel = () => document.querySelector('#reservation-panel');
const message = () => document.querySelector('#reservation-message');

function say(text, tone = 'good', blocks = null) {
  const box = message();
  box.replaceChildren();
  if (!text && !blocks) {
    box.hidden = true;
    box.dataset.tone = '';
    return;
  }
  box.hidden = false;
  box.dataset.tone = tone;
  box.append(node('p', text));
  if (blocks?.length) {
    const list = node('ul', null, 'block-list');
    for (const block of blocks) {
      const li = node('li', null, `block-item block-${block.code}`);
      const head = node('div');
      head.append(node('strong', `${block.label || block.target_id}（${block.target_id}）`),
        chip(block.code === 'quota_exceeded' ? 'quota_exceeded' : block.code));
      li.append(head);
      const water = block.water_seq == null
        ? '目标未登记'
        : `水位序 ${block.water_seq} · 观测版 ${block.revision ?? '—'}${block.end != null ? ` · 结束分钟 ${block.end}` : ''}`;
      li.append(node('p', water, 'block-water'));
      if (block.code === 'quota_exceeded') {
        li.append(node('p', `可信余量 ${number.format(block.trusted_margin)} · 已预占 ${number.format(block.held)} · `
          + `已消耗 ${number.format(block.consumed)} · 尚余 ${number.format(block.free)} · 申请 ${number.format(block.requested)} · 缺口 ${number.format(block.shortfall)}`, 'block-nums'));
      } else if (block.water_detail?.remaining_low != null) {
        li.append(node('p', `预算状态 ${block.budget_status || block.state}；余量上下界 `
          + `${number.format(block.water_detail.remaining_low)} ～ ${number.format(block.water_detail.remaining_high)}`, 'block-nums'));
      }
      li.append(node('p', block.message || '', 'block-msg'));
      list.append(li);
    }
    box.append(list);
  }
}

function targetOptions(selected = '') {
  const select = node('select');
  select.name = 'target';
  for (const target of ledger?.targets || []) {
    const option = node('option', `${target.label} · ${target.target_id}（${stateName[target.water.state]} ${target.water.margin}）`);
    option.value = target.target_id;
    if (target.target_id === selected) option.selected = true;
    select.append(option);
  }
  if (!ledger?.targets?.length) {
    const option = node('option', '请先登记目标');
    option.value = '';
    select.append(option);
  }
  return select;
}

function addItemRow(targetId = '', amount = 10) {
  const rows = document.querySelector('#item-rows');
  const row = node('div', null, 'item-row');
  const targetLabel = node('label', '目标');
  targetLabel.append(targetOptions(targetId));
  const amountLabel = node('label', '坏请求额度');
  const input = node('input');
  input.type = 'number';
  input.name = 'bad_requests';
  input.min = '1';
  input.max = '1000000000000';
  input.value = String(amount);
  input.required = true;
  amountLabel.append(input);
  const remove = node('button', '移除', 'metal item-remove');
  remove.type = 'button';
  remove.setAttribute('aria-label', '移除该目标行');
  remove.addEventListener('click', () => row.remove());
  row.append(targetLabel, amountLabel, remove);
  rows.append(row);
}

function renderTargets() {
  const body = document.querySelector('#target-rows');
  body.replaceChildren();
  if (!ledger.targets.length) {
    const tr = node('tr');
    tr.append(node('td', '尚未登记预算目标，请先用右侧表单登记', 'res-empty-cell'));
    tr.firstElementChild.colSpan = 7;
    body.append(tr);
    return;
  }
  for (const target of ledger.targets) {
    const w = target.water;
    const z = target.totals;
    const tr = node('tr', null, `target-row state-${w.state}`);
    const nameCell = node('td');
    nameCell.append(node('strong', target.label));
    nameCell.append(node('p', target.target_id, 'mono-sub'));
    if (w.basis) nameCell.append(node('p', w.basis, 'basis-sub'));
    const waterCell = node('td');
    const waterLine = node('div', null, 'water-line');
    waterLine.append(chip(w.state), node('span', `序 ${w.seq} · rev ${w.revision}${w.end != null ? ` · end ${w.end}` : ''}`, 'mono-sub'));
    waterCell.append(waterLine);
    if (w.detail?.budget_status && w.state !== 'trusted') {
      waterCell.append(node('p', `${stateName[w.detail.budget_status] || w.detail.budget_status}`
        + (w.detail.remaining_low != null ? `（${number.format(w.detail.remaining_low)} ～ ${number.format(w.detail.remaining_high)}）` : ''), 'basis-sub'));
    }
    const nums = [
      [w.margin, w.state === 'trusted' ? '' : 'num-muted'],
      [z.held, z.held > 0 ? 'num-held' : ''],
      [z.consumed, z.consumed > 0 ? 'num-consumed' : ''],
      [z.released, z.released > 0 ? 'num-released' : ''],
      [z.free, z.free < 0 ? 'num-over' : z.free <= 0 ? 'num-zero' : ''],
    ];
    const cells = [nameCell, waterCell, ...nums.map(([value, cls]) => {
      const td = node('td', number.format(value), `num-cell ${cls}`);
      td.title = cls === 'num-over' ? '账面占用已超过当前可信快照' : '';
      return td;
    })];
    tr.append(...cells);
    body.append(tr);
  }
}

function renderChanges() {
  const holder = document.querySelector('#change-list');
  holder.replaceChildren();
  if (!ledger.changes.length) {
    holder.append(node('p', '暂无变更申请', 'res-empty'));
    return;
  }
  for (const change of ledger.changes) {
    const card = node('article', null, `change-card change-${change.status}`);
    const head = node('header');
    const title = node('div');
    title.append(node('strong', change.change_ref), chip(change.status));
    title.append(node('span', `事件序 ${change.seq}`, 'mono-sub'));
    head.append(title);
    if (change.status === 'held') {
      const actions = node('div', null, 'change-actions');
      const withdraw = node('button', '撤回释放', 'metal settle');
      withdraw.type = 'button';
      withdraw.dataset.action = 'withdraw';
      const confirm = node('button', '确认消耗', 'dark settle');
      confirm.type = 'button';
      confirm.dataset.action = 'confirm';
      actions.append(withdraw, confirm);
      head.append(actions);
    }
    card.append(head);
    const items = node('ul', null, 'change-items');
    for (const item of change.items) {
      const li = node('li');
      li.append(node('span', `${item.label}（${item.target_id}）× ${number.format(item.bad_requests)}`));
      li.append(chip(item.status));
      if (item.status === 'held') {
        li.append(node('span', `授予水位序 ${item.grant_water_seq} / 余量 ${item.margin_at_grant}`, 'mono-sub'));
      }
      items.append(li);
    }
    if (!change.items.length) items.append(node('li', '申请被整笔拒绝，未产生预占行；重复提交同一变更号可找回本结果。', 'res-empty'));
    card.append(items);
    holder.append(card);
  }
}

function renderEvents() {
  const list = document.querySelector('#event-list');
  list.replaceChildren();
  for (const event of ledger.events.slice(-40)) {
    const li = node('li');
    const parts = [
      node('span', `#${event.seq}`, 'mono-sub'),
      node('strong', event.action),
    ];
    if (event.change_ref) parts.push(node('span', event.change_ref, 'mono-sub'));
    if (event.target_id) parts.push(node('span', event.target_id, 'mono-sub'));
    if (event.detail?.water_state) parts.push(chip(event.detail.water_state));
    if (event.detail?.blocks) parts.push(node('span', event.detail.blocks.map(b => `${b.target}:${b.code}`).join('、'), 'mono-sub'));
    li.append(...parts);
    list.append(li);
  }
}

function populateWaterTargets() {
  const select = document.querySelector('#water-target');
  const previous = select.value;
  select.replaceChildren(...targetOptions(previous));
}

function populateItemTargets() {
  for (const select of document.querySelectorAll('#item-rows .item-row select[name=target]')) {
    const previous = select.value;
    select.replaceChildren(...targetOptions(previous));
    if (![...select.options].some(option => option.value === previous)) select.selectedIndex = 0;
  }
}

async function refresh(workspaceId) {
  if (!workspaceId) {
    ledger = null;
    renderTargets();
    renderChanges();
    renderEvents();
    populateWaterTargets();
    populateItemTargets();
    return null;
  }
  ledger = await request(workspacePath(workspaceId, 'reservations'));
  renderTargets();
  renderChanges();
  renderEvents();
  populateWaterTargets();
  populateItemTargets();
  return ledger;
}

async function withBusy(fn) {
  if (busy) return;
  busy = true;
  panel().classList.add('is-busy');
  try {
    await fn();
  } catch (error) {
    say(error.message, 'bad', error.payload?.blocks || null);
  } finally {
    busy = false;
    panel().classList.remove('is-busy');
  }
}

export function initReservationPanel(getWorkspaceId) {
  getWorkspace = getWorkspaceId;
  addItemRow();

  document.querySelector('#add-item').addEventListener('click', () => addItemRow());
  document.querySelector('#reservation-refresh').addEventListener('click', () =>
    withBusy(async () => { await refresh(getWorkspace()); say('台账已刷新'); }));

  document.querySelector('#reservation-apply-form').addEventListener('submit', event => {
    event.preventDefault();
    withBusy(async () => {
      const form = event.currentTarget;
      const changeRef = form.elements.change_ref.value.trim();
      const items = [...document.querySelectorAll('#item-rows .item-row')].map(row => ({
        target: row.querySelector('[name=target]').value,
        bad_requests: Number(row.querySelector('[name=bad_requests]').value),
      })).filter(item => item.target && Number.isInteger(item.bad_requests) && item.bad_requests > 0);
      if (!changeRef || !items.length) throw new Error('请填写变更编号并至少添加一个有效目标额度');
      const receipt = await request(workspacePath(getWorkspace(), 'reservations'), { change_ref: changeRef, items });
      await refresh(getWorkspace());
      say(`变更 ${receipt.change_ref} 已整笔占齐：${receipt.items.map(i => `${i.target_id} ${i.bad_requests}`).join('、')}`, 'good');
      form.elements.change_ref.value = '';
    });
  });

  document.querySelector('#target-register-form').addEventListener('submit', event => {
    event.preventDefault();
    withBusy(async () => {
      const form = event.currentTarget;
      const body = {
        target_id: form.elements.target_id.value.trim(),
        label: form.elements.label.value.trim(),
        revision: Number(form.elements.revision.value),
        margin: Number(form.elements.margin.value),
        basis: form.elements.basis.value.trim(),
      };
      const target = await request(workspacePath(getWorkspace(), 'reservation-targets'), body);
      await refresh(getWorkspace());
      say(`目标 ${target.target_id} 已登记，首份水位 ${target.water.state} / 可信余量 ${target.water.margin}`, 'good');
      form.reset();
      form.elements.revision.value = '1';
      form.elements.margin.value = '100';
    });
  });

  document.querySelector('#water-form').addEventListener('submit', event => {
    event.preventDefault();
    withBusy(async () => {
      const form = event.currentTarget;
      const targetId = form.elements.target_id.value;
      const body = {
        revision: Number(form.elements.revision.value),
        margin: Number(form.elements.margin.value),
        state: form.elements.state.value,
        basis: form.elements.basis.value.trim(),
      };
      const water = await request(workspacePath(getWorkspace(), `reservation-targets/${encodeURIComponent(targetId)}/water`), body);
      await refresh(getWorkspace());
      say(`目标 ${targetId} 新水位已发布：${water.water.state} / 余量 ${water.water.margin}`,
        water.water.state === 'trusted' ? 'good' : 'bad');
      form.elements.basis.value = '';
    });
  });

  document.querySelector('#change-list').addEventListener('click', event => {
    const button = event.target.closest('button.settle');
    if (!button) return;
    const card = button.closest('.change-card');
    const ref = card.querySelector('strong').textContent;
    const action = button.dataset.action;
    withBusy(async () => {
      const view = await request(workspacePath(getWorkspace(), `reservations/${encodeURIComponent(ref)}/${action}`), {});
      await refresh(getWorkspace());
      say(`${ref} 已${action === 'withdraw' ? '撤回释放' : '确认消耗'}（状态 ${stateName[view.status] || view.status}${view.idempotent ? '，重复操作幂等返回' : ''}）`,
        action === 'withdraw' ? 'good' : 'good');
    });
  });
}

export async function refreshReservations(getWorkspaceId) {
  getWorkspace = getWorkspaceId;
  try {
    await refresh(getWorkspace());
  } catch (error) {
    say(error.message, 'bad');
  }
}
