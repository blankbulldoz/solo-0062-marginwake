import { request, workspacePath } from './client.js';
import { node, spanText, stateName } from './elements.js';

const phaseText = {
  active: '燃烧进行中', arming: '超限累计中', pending: '证据未决保持中',
  clearing: '恢复累计中', idle: '无进行中履历',
};
const eventText = { triggered: '首次满足触发', recovered: '满足恢复条件' };

function carryBanner(data) {
  const box = node('div', null, 'carry-banner');
  if (!data.carry_in) {
    box.append(node('p', '片段从首个可核算分钟开始，不依赖片段外的进行中履历。'));
    return box;
  }
  const carry = data.carry_in;
  box.dataset.phase = carry.status;
  const head = node('p', `片段从事件中间开始 · 当前承接：${phaseText[carry.status] || stateName[carry.status] || carry.status}`, 'carry-head');
  box.append(head, node('p', carry.basis));
  if (carry.observed_active_minutes?.length) {
    box.append(node('p', `已确认的双窗超限分钟：${carry.observed_active_minutes.join('、')}`));
  }
  if (carry.unknown_minutes?.length) {
    box.append(node('p', `片段前已累计的未决分钟：${carry.unknown_minutes.join('、')}`));
  }
  return box;
}

function timeline(data, onTrace) {
  const wrap = node('div', null, 'timeline-scroll');
  const strip = node('div', null, 'timeline');
  const ticks = data.minutes.map(row => row.tick);
  const start = ticks[0];
  for (const row of data.minutes) {
    const cell = node('button', String(row.tick), `tick h-${row.phase}`);
    cell.type = 'button';
    cell.dataset.phase = row.phase;
    cell.dataset.state = row.state;
    cell.title = `分钟 ${row.tick} · ${phaseText[row.phase]} · 双窗：${stateName[row.state]}`
      + (row.event ? ` · ${eventText[row.event]}` : '');
    if (row.event) cell.classList.add('has-event');
    if (row.missing_sources.length) cell.classList.add('has-gap');
    cell.addEventListener('click', () => onTrace(row, data, cell));
    strip.append(cell);
  }
  wrap.append(strip);
  const axis = node('div', null, 'timeline-axis');
  axis.append(node('span', `分钟 ${start}`), node('span', `分钟 ${ticks[ticks.length - 1]}`));
  const holder = node('div');
  holder.append(wrap, axis);
  return holder;
}

function episodeCards(data) {
  const wrap = node('div', null, 'episode-grid');
  if (!data.episodes.length) {
    wrap.append(node('p', '查询片段内没有燃烧履历。'));
    return wrap;
  }
  for (const episode of data.episodes) {
    const card = node('article', null, 'episode-card');
    card.dataset.status = episode.status;
    const heading = node('h3', `履历 ${episode.index} · ${episode.status === 'open' ? '进行中' : '已关闭'}`);
    card.append(heading);
    const facts = node('ul', null, 'episode-facts');
    const lines = [
      `首次满足触发：分钟 ${episode.triggered}（超限起点 ${episode.onset}）`,
      `进行中区间：${episode.active_spans.map(spanText).join('、') || '无'}`,
      `证据未决区间：${episode.pending_spans.map(spanText).join('、') || '无'}`,
    ];
    if (episode.status === 'closed') {
      lines.push(`首个清除分钟：${episode.clear_from}，满足恢复：分钟 ${episode.recovered}`);
      lines.push(`恢复累计区间：${episode.clearing_spans.map(spanText).join('、')}`);
    } else {
      lines.push('恢复累计尚未开始或被证据缺口中断，履历保持打开。');
    }
    if (episode.clipped_head || episode.clipped_tail) {
      lines.push(`片段截断：${episode.clipped_head ? '起点前已开始 ' : ''}${episode.clipped_tail ? '终点后仍在继续' : ''}`);
    }
    for (const line of lines) facts.append(node('li', line));
    card.append(facts);
    const basis = node('p', `触发依据分钟 ${episode.trigger_basis.join('、')}`
      + (episode.recovery_basis.length ? `；恢复依据分钟 ${episode.recovery_basis.join('、')}` : ''),
      'episode-basis');
    card.append(basis);
    wrap.append(card);
  }
  return wrap;
}

function rulesBlock(data) {
  const box = node('div', null, 'rule-block');
  box.append(node('h3', '累计口径（证据空缺时可继续与必须重置的累计）'));
  const list = node('ul');
  for (const line of data.rules) list.append(node('li', line));
  box.append(list);
  return box;
}

export async function showHistory(workspace, form, onTrace) {
  const fields = Object.fromEntries(new FormData(form).entries());
  const params = {
    start: fields.start, end: fields.end, trigger: fields.trigger,
    recover: fields.recover, revision: fields.revision,
  };
  const data = await request(workspacePath(workspace, 'burn-history', params));
  document.querySelector('#history-caption').textContent =
    `观测水位 ${data.revision} · ${spanText(data.span)} · 连续超限 ${data.trigger_limit} 分钟、连续清除 ${data.recover_limit} 分钟`;
  document.querySelector('#history-carry').replaceChildren(carryBanner(data));
  document.querySelector('#history-timeline').replaceChildren(timeline(data, onTrace));
  document.querySelector('#history-episodes').replaceChildren(episodeCards(data));
  document.querySelector('#history-rules').replaceChildren(rulesBlock(data));
  return data;
}

export { phaseText };
