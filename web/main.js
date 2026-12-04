import { showVerdict, showWindows } from './assessment.js';
import { readFile, request, workspacePath } from './client.js';
import { showCoverage, showTrace } from './coverage.js';
import { appendRow, collectDraft, seedDraft, setupDraft } from './draft.js';
import { node, stateName } from './elements.js';
import { showContrast, showCross, showEvidence } from './records.js';

const assessment = document.querySelector('#assessment-form');
const workspace = document.querySelector('#workspace');
const revision = document.querySelector('#revision');
const trace = document.querySelector('#trace');
const contrast = document.querySelector('#contrast-form');
const seal = document.querySelector('#seal-form');
const cross = document.querySelector('#cross-form');
const intake = document.querySelector('#import-panel');
const status = document.querySelector('#status');
const results = document.querySelector('#results');
const empty = document.querySelector('#empty');
let details;
let activeReport;
let traceButton;
let busy = false;

function say(message, tone = 'good') {
  status.textContent = message;
  status.hidden = !message;
  status.dataset.tone = tone;
}

function run(action) {
  return async event => {
    event?.preventDefault();
    if (busy) return;
    busy = true;
    workspace.disabled = true;
    say('');
    try { await action(event); }
    catch (error) { say(error.message, 'bad'); }
    finally {
      busy = false;
      workspace.disabled = !workspace.options.length;
    }
  };
}

function clearReport() {
  results.hidden = true;
  empty.hidden = false;
  activeReport = undefined;
  trace.hidden = true;
  traceButton = undefined;
  for (const id of ['#contrast-result', '#cross-result']) {
    const panel = document.querySelector(id);
    panel.className = '';
    panel.replaceChildren();
  }
}

function caliberOptions() {
  return details.calibers.map(item => {
    const option = node('option', `口径 ${item.caliber} · ${item.note || '契约豁免'}`);
    option.value = item.caliber;
    return option;
  });
}

function syncCalibers() {
  const keep = [cross.elements.origin_caliber.value, cross.elements.target_caliber.value];
  cross.elements.origin_caliber.replaceChildren(...caliberOptions());
  cross.elements.target_caliber.replaceChildren(...caliberOptions());
  if (keep[0] !== '') cross.elements.origin_caliber.value = keep[0];
  if (keep[1] !== '') cross.elements.target_caliber.value = keep[1];
}

function seedRevision() {
  syncCalibers();
  cross.elements.origin_caliber.value = Math.max(0, details.caliber - 1);
  cross.elements.target_caliber.value = details.caliber;
  setupDraft(details.contract.sources);
  seedDraft(details.calibers.find(item => item.caliber === details.caliber).exemptions);
  document.querySelector('#draft-note').value = '';
}

async function selectWorkspace(selected) {
  const entries = await request(workspacePath());
  workspace.replaceChildren(...entries.map(entry => {
    const option = node('option', entry.title);
    option.value = entry.id;
    return option;
  }));
  if (entries.some(entry => entry.id === selected)) workspace.value = selected;
  await setup();
}

async function setup() {
  clearReport();
  details = undefined;
  if (!workspace.value) return;
  details = await request(workspacePath(workspace.value));
  const contract = details.contract;
  document.querySelector('#workspace-title').textContent = contract.title;
  revision.value = '';
  revision.max = details.revision;
  revision.placeholder = `最新 ${details.revision}`;
  const end = assessment.elements.end;
  end.min = contract.policy.budget_window;
  if (Number(end.value) < Number(end.min)) end.value = end.min;
  contrast.elements.origin.value = Math.max(0, details.revision - 1);
  contrast.elements.target.value = Math.max(1, details.revision);
  cross.elements.origin.value = Math.max(0, details.revision - 1);
  cross.elements.target.value = Math.max(1, details.revision);
  seedRevision();
  await assess();
}

async function assess() {
  if (!details) throw new Error('请先导入工作区契约');
  clearReport();
  const params = { end: assessment.elements.end.value, revision: revision.value };
  const report = await request(workspacePath(workspace.value, 'assessment', params));
  activeReport = report;
  showVerdict(report);
  showWindows(report);
  showCoverage(report, details.contract, openTrace);
  showEvidence(details.evidence, workspace.value);
  seal.querySelector('button').disabled = report.revision !== details.revision;
  results.hidden = false;
  empty.hidden = true;
}

async function openTrace(source, button) {
  await run(async () => {
    if (traceButton === button) {
      trace.hidden = true;
      button.setAttribute('aria-expanded', 'false');
      traceButton = undefined;
      return;
    }
    const { end, revision } = activeReport;
    const payload = await request(workspacePath(workspace.value, `trace/${encodeURIComponent(source)}`, { end, revision }));
    traceButton?.setAttribute('aria-expanded', 'false');
    traceButton = button;
    button.setAttribute('aria-expanded', 'true');
    showTrace(payload);
  })();
}

async function openCross() {
  const result = await request(workspacePath(workspace.value, 'contrast', {
    end: activeReport.end,
    origin: cross.elements.origin.value,
    target: cross.elements.target.value,
    origin_caliber: cross.elements.origin_caliber.value,
    target_caliber: cross.elements.target_caliber.value,
  }));
  showCross(result, workspace.value);
}

assessment.addEventListener('submit', run(async () => {
  if (workspace.value) {
    details = await request(workspacePath(workspace.value));
    revision.max = details.revision;
    revision.placeholder = `最新 ${details.revision}`;
    syncCalibers();
  }
  await assess();
}));
workspace.addEventListener('change', run(setup));
contrast.addEventListener('submit', run(async () => {
  const origin = contrast.elements.origin.value;
  const target = contrast.elements.target.value;
  const result = await request(workspacePath(workspace.value, 'contrast', { end: activeReport.end, origin, target }));
  showContrast(result, details.contract.sources);
}));
cross.addEventListener('submit', run(openCross));
seal.addEventListener('submit', run(async () => {
  const { end, revision } = activeReport;
  const packet = await request(workspacePath(workspace.value, 'evidence'), { end, revision, change_ref: seal.elements.change.value });
  details = await request(workspacePath(workspace.value));
  showEvidence(details.evidence, workspace.value);
  say(`已封存 ${packet.change_ref} · 观测水位 ${packet.revision} · 口径 ${packet.caliber}`);
}));
document.querySelector('#draft-add').addEventListener('click', () => appendRow());
document.querySelector('#draft-preview').addEventListener('click', run(async () => {
  const result = await request(workspacePath(workspace.value, 'exemptions/preview'), {
    end: activeReport.end,
    origin: Number(cross.elements.origin.value),
    target: Number(cross.elements.target.value),
    exemptions: collectDraft(),
  });
  showCross(result, workspace.value);
  say('预演完成 · 草案尚未确认，确认后才生成新口径');
}));
document.querySelector('#draft-confirm').addEventListener('click', run(async () => {
  const before = details.caliber;
  const outcome = await request(workspacePath(workspace.value, 'exemptions'), {
    base: before,
    note: document.querySelector('#draft-note').value.trim(),
    exemptions: collectDraft(),
  });
  details = await request(workspacePath(workspace.value));
  seedRevision();
  await assess();
  if (outcome.created) {
    cross.elements.origin_caliber.value = before;
    cross.elements.target_caliber.value = outcome.caliber;
    await openCross();
    say(`豁免修订已确认 · 当前口径 ${outcome.caliber}，旧凭证仍按签发口径复算`);
  } else {
    say(`修订内容与当前口径一致 · 仍为口径 ${outcome.caliber}`);
  }
}));
document.querySelector('#import-toggle').addEventListener('click', event => {
  intake.hidden = !intake.hidden;
  event.currentTarget.setAttribute('aria-expanded', String(!intake.hidden));
});
document.querySelector('#import-form').addEventListener('submit', run(async event => {
  const form = event.currentTarget;
  const body = await readFile(form.elements.file.files[0]);
  const kind = form.elements.kind.value;
  if (kind === 'contract') {
    const created = await request(workspacePath(), body);
    await selectWorkspace(created.contract.id);
    say('工作区契约已登记');
  } else if (!workspace.value) {
    throw new Error('请先选择工作区');
  } else if (kind === 'samples') {
    const outcome = await request(workspacePath(workspace.value, 'samples'), body);
    await setup();
    say(`追加 ${outcome.inserted} 个观测点 · 当前水位 ${outcome.revision}`);
  } else {
    const outcome = await request(workspacePath(workspace.value, 'verify'), body);
    say(`复算一致 · ${outcome.packet.change_ref} · 水位 ${outcome.packet.revision} · 口径 ${outcome.packet.caliber} · ${stateName[outcome.packet.report.gate.state]}`);
  }
  form.reset();
  intake.hidden = true;
  document.querySelector('#import-toggle').setAttribute('aria-expanded', 'false');
}));
run(() => selectWorkspace())();
