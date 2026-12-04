import { chip, node, row, spanText } from './elements.js';

const segmentNames = { observed: '可信差量', epoch: '跨进程代次', gap: '跨度超限' };

export function parsePoints(text) {
  const lines = text.split('\n').map(line => line.trim()).filter(Boolean);
  if (!lines.length) throw new Error('请至少填写一个纠正点');
  return lines.map((line, index) => {
    const parts = line.split(/\s+/);
    if (parts.length !== 5) throw new Error(`第 ${index + 1} 行应为：采集源 分钟 代次 累计请求 累计坏请求`);
    const [source, tickText, epoch, totalText, badText] = parts;
    const tick = Number(tickText);
    const total = Number(totalText);
    const bad = Number(badText);
    if (!Number.isInteger(tick) || !Number.isInteger(total) || !Number.isInteger(bad) || total < 0 || bad < 0) {
      throw new Error(`第 ${index + 1} 行的分钟与计数须为非负整数`);
    }
    if (bad > total) throw new Error(`第 ${index + 1} 行的累计坏请求不能超过累计请求`);
    return { source, tick, epoch, total, bad };
  });
}

export function correctionBody(form, end, commit) {
  const body = {
    revision: Number(form.elements.revision.value),
    reason: form.elements.reason.value.trim(),
    operator: form.elements.operator.value.trim(),
    end,
    corrections: parsePoints(form.elements.points.value),
  };
  if (commit) body.request_id = form.elements.request_id.value.trim();
  return body;
}

function deltaText(segment) {
  if (!segment || segment.good == null) return '—';
  return `好 ${segment.good} · 坏 ${segment.bad}`;
}

function gateLine(label, gate) {
  const line = node('p', `${label}　`);
  line.append(chip(gate.state), document.createTextNode(
    gate.reasons.length ? `　${gate.reasons.join('、')}` : '　无附加理由'));
  return line;
}

export function showPreview(target, preview) {
  target.replaceChildren();
  target.className = 'correction-preview outcomes';
  target.append(node('h3', `预览：水位 ${preview.base_revision} → ${preview.revision} · 结束分钟 ${preview.end}`));
  const summary = node('p',
    `值守人 ${preview.operator} · 理由：${preview.reason} · 替换 ${preview.points.length} 个采集点`);
  target.append(summary);
  target.append(gateLine('纠正前准入', preview.gate_before));
  target.append(gateLine('纠正后准入', preview.gate_after));

  const pointTable = node('table');
  const pointHead = node('thead');
  pointHead.append(row('th', ['采集源', '分钟', '代次', '原累计请求 / 坏', '新累计请求 / 坏']));
  const pointBody = node('tbody');
  for (const point of preview.points) {
    pointBody.append(row('td', [point.source, point.tick, point.epoch,
      `${point.before.total} / ${point.before.bad}`, `${point.after.total} / ${point.after.bad}`]));
  }
  pointTable.replaceChildren(pointHead, pointBody);
  target.append(node('h4', '被替换的采集点（沿用原采集身份）'), pointTable);

  const spanHead = node('thead');
  spanHead.append(row('th', ['采集源', '受影响采集区间', '原差量', '纠正后差量', '是否重算']));
  const spanBody = node('tbody');
  for (const span of preview.affected_spans) {
    spanBody.append(row('td', [span.source, spanText(span.span),
      `${segmentNames[span.before?.kind] || '—'}（${deltaText(span.before)}）`,
      `${segmentNames[span.after?.kind] || '—'}（${deltaText(span.after)}）`,
      span.changed ? '是' : '否']));
  }
  const spanTable = node('table');
  spanTable.append(spanHead, spanBody);
  target.append(node('h4', '受影响的采集区间（越过被修分钟，覆盖相邻差量）'), spanTable);

  const coverageLines = [];
  for (const [source, change] of Object.entries(preview.coverage_changes)) {
    if (change.gained.length) coverageLines.push(node('p', `${source} 新增覆盖 ${change.gained.map(spanText).join('、')}`));
    if (change.lost.length) coverageLines.push(node('p', `${source} 新增缺口 ${change.lost.map(spanText).join('、')}`));
  }
  target.append(node('h4', '采集覆盖与准入变化'),
    coverageLines.length ? node('div', ...coverageLines) : node('p', '源分钟覆盖无变化，但区间内计数与准入已重算。'));
}

export function showHistory(target, history, sources) {
  target.replaceChildren();
  if (!history.length) return;
  target.append(node('h3', '纠正值守记录'));
  const list = node('ul', null, 'evidence-list');
  for (const entry of history) {
    const item = node('li');
    const points = entry.points.map(point =>
      `${point.source}@${point.tick}（${point.epoch}）：${point.before.bad}→${point.after.bad}`).join('；');
    const text = `水位 ${entry.base_revision}→${entry.revision} · ${entry.operator} · ${entry.reason} · ${points}`;
    const label = node('strong', text);
    label.title = text;
    item.append(label);
    list.append(item);
  }
  target.append(list);
}

export function clearPreview(target) {
  target.replaceChildren();
  target.className = '';
}
