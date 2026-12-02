import { workspacePath } from './client.js';
import { chip, node, spanText } from './elements.js';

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

export function showEvidence(items, workspace) {
  const target = document.querySelector('#evidence-list');
  target.replaceChildren();
  if (!items.length) return;
  const list = node('ul', null, 'evidence-list');
  for (const item of items) {
    const entry = node('li');
    const label = node('strong', `${item.change_ref} · 分钟 ${item.end_tick} · 水位 ${item.revision}`);
    label.title = label.textContent;
    const link = node('a', '下载凭证');
    link.href = workspacePath(workspace, `evidence/${item.id}`);
    link.setAttribute('aria-label', `下载 ${item.change_ref} 的发布凭证`);
    entry.append(label, link);
    list.append(entry);
  }
  target.append(list);
}
