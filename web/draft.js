import { node } from './elements.js';

let sources = [];

export function setupDraft(sourceList) {
  sources = sourceList;
}

function buildRow(entry) {
  const row = node('div', null, 'draft-row');
  const source = node('select');
  source.append(...sources.map(item => {
    const option = node('option', item.label);
    option.value = item.id;
    return option;
  }));
  source.value = entry.source;
  source.setAttribute('aria-label', '采集源');
  const start = node('input');
  start.type = 'number';
  start.min = '0';
  start.required = true;
  start.value = entry.span[0];
  start.setAttribute('aria-label', '起始分钟');
  const end = node('input');
  end.type = 'number';
  end.min = '1';
  end.required = true;
  end.value = entry.span[1];
  end.setAttribute('aria-label', '结束分钟');
  const reason = node('input');
  reason.maxLength = 96;
  reason.required = true;
  reason.placeholder = '豁免原因';
  reason.value = entry.reason;
  const remove = node('button', '移除');
  remove.type = 'button';
  remove.className = 'metal';
  remove.addEventListener('click', () => row.remove());
  row.append(source, start, end, reason, remove);
  row.dataset.exemptId = entry.id || '';
  return row;
}

export function seedDraft(exemptions) {
  const rows = document.querySelector('#draft-rows');
  rows.replaceChildren(...exemptions.map(buildRow));
}

export function appendRow() {
  const rows = document.querySelector('#draft-rows');
  const source = sources[0]?.id || '';
  rows.append(buildRow({ source, span: [0, 1], reason: '' }));
}

export function collectDraft() {
  return [...document.querySelectorAll('#draft-rows .draft-row')].map(row => {
    const [source, start, end, reason] = row.querySelectorAll('select, input');
    const span = [Number(start.value), Number(end.value)];
    return {
      id: row.dataset.exemptId || `${source.value}-${span[0]}-${span[1]}`,
      source: source.value,
      span,
      reason: reason.value.trim(),
    };
  });
}
