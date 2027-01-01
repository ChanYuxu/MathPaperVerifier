import {esc, fileUrl, offlineFile} from './common.js';
import {mountReportAnnotations} from './verifier-annotations.js';
import {render} from './verifier-workbench.js';
import {readDeferredEvidence} from './verifier-local-evidence.js';

const data = JSON.parse(document.getElementById('offline-reader-data').textContent);
const workbench = document.getElementById('tab-content');
const dialog = document.getElementById('offline-file');
const title = dialog.querySelector('h2');
const content = dialog.querySelector('[data-offline-content]');
const download = dialog.querySelector('[data-offline-download]');
let previewUrl;

function show() {
  render(workbench, data);
}
window.addEventListener('hashchange', show);
window.addEventListener('pagehide', () => workbench.pmrCaptureReading?.());
dialog.querySelector('[data-offline-close]').addEventListener('click', () => dialog.close());

function clearPreview() {
  content.replaceChildren();
  if (previewUrl) URL.revokeObjectURL(previewUrl);
  previewUrl = null;
}
dialog.addEventListener('close', clearPreview);

async function previewCompressed(file, preview) {
  preview.textContent = '正在读取归档证据…';
  try {
    let blob;
    if (file.deferred) {
      blob = new Blob([await readDeferredEvidence(file.deferred)], {type:'text/plain;charset=utf-8'});
    } else {
      const packed = data.offline.compressed[file.gzip];
      const bytes = Uint8Array.from(atob(packed), c => c.charCodeAt(0));
      const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'));
      blob = await new Response(stream, {headers:{'Content-Type':'text/plain;charset=utf-8'}}).blob();
    }
    const limit = 128 * 1024;
    const text = await blob.slice(0, limit).text();
    if (!preview.isConnected) return;
    previewUrl = URL.createObjectURL(blob);
    download.href = previewUrl;
    download.hidden = false;
    preview.textContent = text + (blob.size > limit ? '\n\n仅显示前 128 KB，可下载完整证据。' : '');
  } catch {
    if (preview.isConnected) preview.textContent = '浏览器无法读取这份压缩证据。可在完整导出目录中查看原始文件。';
  }
}

document.addEventListener('click', event => {
  const button = event.target.closest('[data-file]');
  if (!button) return;
  const path = button.dataset.file;
  clearPreview();
  if (path === 'audit') {
    title.textContent = '完整核验报告';
    download.hidden = true;
    const frame = document.createElement('iframe');
    frame.title = '完整核验报告';
    frame.setAttribute('sandbox', 'allow-scripts');
    frame.srcdoc = '<!doctype html>' + document.getElementById('offline-audit').innerHTML;
    content.append(frame);
  } else {
    const file = offlineFile(data, path);
    title.textContent = data.files.find(row => row.path === path)?.name || path;
    download.hidden = !file || Boolean(file.gzip || file.deferred);
    if (file) {
      download.download = title.textContent;
      if (!download.hidden) download.href = fileUrl(data, path, true);
    }
    if (file?.type === 'application/pdf') {
      download.click();
      return;
    }
    if (file?.type === 'image/png') {
      const image = document.createElement('img');
      image.className = 'frozen-page-preview';
      image.alt = title.textContent;
      image.src = fileUrl(data, path);
      content.append(image);
    } else {
      const text = document.createElement('pre');
      text.textContent = file?.text ?? '当前导出中没有这份证据。';
      content.append(text);
      if (file?.gzip || file?.deferred) previewCompressed(file, text);
    }
  }
  if (!dialog.open) dialog.showModal();
});

if (data.offline.notices.length) {
  const notes = document.createElement('details');
  notes.className = 'offline-notices compact-details';
  notes.innerHTML = '<summary>离线资料缺项</summary><ul>' +
    data.offline.notices.map(note => '<li>' + esc(note) + '</li>').join('') + '</ul>';
  workbench.before(notes);
}
mountReportAnnotations(data, workbench);
show();
