import { showVerdict, showWindows } from './assessment.js';
import { readFile, request, workspacePath } from './client.js';
import { correctionBody, showHistory, showPreview, clearPreview } from './correction.js';
import { showCoverage, showTrace } from './coverage.js';
import { node, stateName } from './elements.js';
import { showContrast, showEvidence } from './records.js';

const assessment = document.querySelector('#assessment-form');
const workspace = document.querySelector('#workspace');
const revision = document.querySelector('#revision');
const trace = document.querySelector('#trace');
const contrast = document.querySelector('#contrast-form');
const seal = document.querySelector('#seal-form');
const intake = document.querySelector('#import-panel');
const status = document.querySelector('#status');
const results = document.querySelector('#results');
const empty = document.querySelector('#empty');
const correctionForm = document.querySelector('#correction-form');
const correctionPreview = document.querySelector('#correction-preview');
const correctionHistory = document.querySelector('#correction-history');
const correctionCommit = document.querySelector('#correction-commit');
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
  const difference = document.querySelector('#contrast-result');
  difference.className = '';
  difference.replaceChildren();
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
  correctionForm.elements.revision.value = details.revision;
  correctionCommit.disabled = true;
  clearPreview(correctionPreview);
  showHistory(correctionHistory, details.corrections || [], details.contract.sources);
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

assessment.addEventListener('submit', run(async () => {
  if (workspace.value) {
    details = await request(workspacePath(workspace.value));
    revision.max = details.revision;
    revision.placeholder = `最新 ${details.revision}`;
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
seal.addEventListener('submit', run(async () => {
  const { end, revision } = activeReport;
  const packet = await request(workspacePath(workspace.value, 'evidence'), { end, revision, change_ref: seal.elements.change.value });
  details = await request(workspacePath(workspace.value));
  showEvidence(details.evidence, workspace.value);
  say(`已封存 ${packet.change_ref} · 观测水位 ${packet.revision}`);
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
    say(`复算一致 · ${outcome.packet.change_ref} · 水位 ${outcome.packet.revision} · ${stateName[outcome.packet.report.gate.state]}`);
  }
  form.reset();
  intake.hidden = true;
  document.querySelector('#import-toggle').setAttribute('aria-expanded', 'false');
}));

document.querySelector('#correction-preview').addEventListener('click', run(async () => {
  if (!activeReport) throw new Error('请先选择工作区并核算');
  const body = correctionBody(correctionForm, activeReport.end, false);
  const preview = await request(workspacePath(workspace.value, 'corrections/preview'), body);
  showPreview(correctionPreview, preview);
  correctionCommit.disabled = false;
  say('纠正预览已生成，确认区间与准入变化后再提交');
}));

correctionForm.addEventListener('submit', run(async () => {
  if (!activeReport) throw new Error('请先选择工作区并核算');
  const body = correctionBody(correctionForm, activeReport.end, true);
  const outcome = await request(workspacePath(workspace.value, 'corrections'), body);
  say(`成组纠正已提交 · 水位 ${outcome.base_revision} → ${outcome.revision} · 替换 ${outcome.replaced} 点`);
  correctionCommit.disabled = true;
  await selectWorkspace(workspace.value);
}));
run(() => selectWorkspace())();
