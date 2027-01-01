import {esc, readerHref} from './common.js';
import {nodeName} from './research-view.js';

const schema = 'pmr-verifier-annotations/1';
const states = new Set(['open', 'resolved']);
const storageUnavailable = '此浏览器无法在本机保存批注。离开前请导出 JSON。';
const versions = new Map();

export function reportAnnotations(data) {
  const {report, current_artifact, subject_sha256} = data.role_data;
  if (!current_artifact || !/^[a-f0-9]{64}$/.test(subject_sha256) || !Array.isArray(report?.nodes)) return null;
  const binding = {run_id: data.run.id ?? data.run.key, subject_id: current_artifact, subject_sha256};
  const storageKey = [schema, ...Object.values(binding)].join('/');
  if (versions.has(storageKey)) return versions.get(storageKey);
  const ids = new Set([null, ...report.nodes.map(node => node?.id).filter(id => typeof id === 'string' && id.trim())]);
  let notes = new Map(), available = false;
  const pending = new Map();
  const validNote = note => typeof note?.text === 'string' && note.text.trim() && states.has(note.state);

  function decode(raw) {
    let value;
    try {
      value = JSON.parse(raw);
    } catch {
      throw new Error('无法读取这份批注 JSON。');
    }
    if (value?.schema_version !== schema || !Array.isArray(value.notes))
      throw new Error('这份文件的批注格式无效。');
    if (Object.entries(binding).some(([key, expected]) => value[key] !== expected))
      throw new Error('这份批注属于另一份报告版本。');
    const entries = new Map();
    for (const row of value.notes) {
      if (!ids.has(row?.node) || entries.has(row.node) || !validNote(row))
        throw new Error('这份文件包含无效或重复的批注。');
      entries.set(row.node, {text: row.text, state: row.state});
    }
    return entries;
  }
  function serialize() {
    const rows = [...notes].map(([node, note]) => ({node, ...note}));
    return JSON.stringify({schema_version: schema, ...binding, notes: rows}, null, 2) + '\n';
  }
  function refresh() {
    try {
      const saved = localStorage.getItem(storageKey);
      const latest = saved === null ? new Map() : decode(saved);
      for (const [id, note] of pending) {
        if (note === null) latest.delete(id);
        else latest.set(id, note);
      }
      notes = latest;
      available = pending.size === 0;
    } catch {
      available = false;
    }
  }
  function persist() {
    try {
      localStorage.setItem(storageKey, serialize());
      pending.clear();
      available = true;
    } catch {
      available = false;
    }
  }
  function set(node, note, before) {
    if (!ids.has(node) || note !== null && !validNote(note)) return false;
    refresh();
    const current = notes.get(node);
    if (before !== undefined && (current?.text !== before?.text || current?.state !== before?.state)) return false;
    if (note === null) notes.delete(node);
    else notes.set(node, note);
    pending.set(node, note);
    persist();
    return true;
  }
  function merge(raw) {
    const incoming = decode(raw);
    refresh();
    let added = 0;
    for (const [id, note] of incoming) {
      if (notes.has(id)) continue;
      notes.set(id, note);
      pending.set(id, note);
      added++;
    }
    if (added) persist();
    return {added, kept:incoming.size - added};
  }
  refresh();
  const store = {binding, refresh, set, merge, serialize, has:node => ids.has(node),
    get:node => notes.get(node) ?? null, get available() { return available; }, get size() { return notes.size; }};
  versions.set(storageKey, store);
  return store;
}

export function downloadReviewNotes(store, document) {
  store.refresh();
  const url = URL.createObjectURL(new Blob([store.serialize()], {type: 'application/json'}));
  const link = Object.assign(document.createElement('a'), {href: url, download: 'verifier-annotations.json'});
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function reviewNoteHTML(node = null) {
  return `<details class="verifier-review-note" data-verifier-review-note="${esc(node ?? '')}" open hidden>
    <summary>${node === null?'整稿审阅摘要':'条目批注'} <small></small></summary><p></p></details>`;
}

export function displayReviewNotes(container, store) {
  if (!store) return;
  for (const slot of container.querySelectorAll('[data-verifier-review-note]')) {
    const note = store.get(slot.dataset.verifierReviewNote || null);
    slot.hidden = !note;
    if (!note) continue;
    slot.querySelector('small').textContent = note.state === 'resolved' ? '已处理' : '待跟进';
    slot.querySelector('p').textContent = note.text;
  }
}

export function mountReportAnnotations(data, workbench) {
  const store = reportAnnotations(data);
  const opener = document.querySelector('[data-offline-annotations]');
  const dialog = document.getElementById('offline-annotations');
  if (!store || !opener || !dialog) return;
  const target = dialog.querySelector('#offline-note-target');
  const text = dialog.querySelector('#offline-note-text');
  const state = dialog.querySelector('#offline-note-state');
  const remove = dialog.querySelector('[data-note-delete]');
  const jump = dialog.querySelector('[data-note-jump]');
  const file = dialog.querySelector('[data-note-file]');
  const storageStatus = dialog.querySelector('[data-note-storage]');
  const message = dialog.querySelector('[data-note-message]');
  const labels = new Map([['', '整份报告']]);
  for (const node of data.role_data.report.nodes) {
    if (!node?.id || !store.has(node.id)) continue;
    const name = data.presentation.nodes[node.id]?.title || nodeName(node);
    labels.set(node.id, name === node.id ? name : name + ' · ' + node.id);
  }
  const options = new Map();
  for (const [id, label] of labels) {
    const option = new Option(label, id);
    options.set(id, option);
    target.add(option);
  }
  let draft, timer;

  function reflectEntries() {
    opener.querySelector('small').textContent = store.size ? ' ' + store.size : '';
    for (const [id, option] of options) {
      const label = labels.get(id) + (store.get(id || null) ? ' · 有批注' : '');
      if (option.text !== label) option.text = label;
    }
    remove.disabled = !store.get(target.value || null);
  }
  workbench.pmrRefreshAnnotationDialog = reflectEntries;
  storageStatus.textContent = store.available ? '批注按报告版本自动保存在此浏览器，可用 JSON 转移。' : storageUnavailable;
  reflectEntries();

  function save() {
    clearTimeout(timer);
    if (!draft) return;
    store.set(draft.node, draft.note);
    draft = null;
    storageStatus.textContent = store.available ? '批注已保存在此浏览器，可用 JSON 转移。' : storageUnavailable;
    reflectEntries();
    workbench.pmrRefreshReviewNotes?.();
  }
  function showEntry() {
    const id = target.value, note = store.get(id || null);
    text.value = note?.text ?? '';
    state.value = note?.state ?? 'open';
    remove.disabled = !note;
    jump.hidden = !id;
    if (id) jump.href = readerHref(data, {view: 'graph', graph: null, node: id, decl: null, part: null, section: null, check: null, step: null});
  }
  function edit() {
    const note = text.value.trim() ? {text: text.value, state: state.value} : null;
    draft = {node: target.value || null, note};
    remove.disabled = note === null;
    clearTimeout(timer);
    timer = setTimeout(save, 250);
  }
  function open(id) {
    save();
    store.refresh();
    message.hidden = true;
    target.value = id;
    showEntry();
    reflectEntries();
    dialog.showModal();
  }
  opener.addEventListener('click', () => open(''));
  workbench.addEventListener('click', event => {
    const button = event.target.closest('[data-offline-annotation-node]');
    if (button && labels.has(button.dataset.offlineAnnotationNode)) open(button.dataset.offlineAnnotationNode);
  });
  target.addEventListener('change', () => {
    save();
    showEntry();
  });
  text.addEventListener('input', edit);
  state.addEventListener('change', () => {
    if (text.value.trim()) edit();
  });
  remove.addEventListener('click', () => {
    text.value = '';
    state.value = 'open';
    edit();
    save();
    text.focus();
  });
  dialog.querySelector('[data-note-close]').addEventListener('click', () => dialog.close());
  dialog.addEventListener('close', save);
  jump.addEventListener('click', () => dialog.close());
  window.addEventListener('pagehide', save);

  dialog.querySelector('[data-note-export]').addEventListener('click', () => {
    save();
    downloadReviewNotes(store, document);
  });
  dialog.querySelector('[data-note-import]').addEventListener('click', () => file.click());
  file.addEventListener('change', async () => {
    const selected = file.files[0];
    file.value = '';
    if (!selected) return;
    try {
      const raw = await selected.text();
      save();
      const {added, kept} = store.merge(raw);
      showEntry();
      reflectEntries();
      workbench.pmrRefreshReviewNotes?.();
      storageStatus.textContent = store.available ? '批注已保存在此浏览器，可用 JSON 转移。' : storageUnavailable;
      message.textContent = '已导入 ' + added + ' 条批注。' + (kept ? '已保留 ' + kept + ' 条本机已有批注。' : '');
    } catch (error) {
      message.textContent = error.message;
    }
    message.hidden = false;
  });
}
