import {esc, fileUrl, offlineFile} from './common.js';

export async function readDeferredEvidence(digest) {
  if (!/^[a-f0-9]{64}$/.test(digest)) throw new Error('Invalid Lean evidence hash');
  const packed = document.getElementById('offline-lean-evidence-' + digest);
  if (!packed) throw new Error('Missing archived Lean evidence');
  const bytes = Uint8Array.from(atob(packed.textContent), char => char.charCodeAt(0));
  const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'));
  return new Response(stream).arrayBuffer();
}

async function readEvidence(data, path, expected) {
  let bytes;
  if (data.offline) {
    if (offlineFile(data, path)?.deferred !== expected) throw new Error('Stale offline binding');
    bytes = await readDeferredEvidence(expected);
  } else {
    const response = await fetch(fileUrl(data, path));
    if (!response.ok) throw new Error('Unavailable frozen Lean evidence');
    bytes = await response.arrayBuffer();
  }
  const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', bytes));
  const actual = Array.from(digest, value => value.toString(16).padStart(2, '0')).join('');
  if (actual !== expected) throw new Error('Stale Lean evidence');
  return new TextDecoder('utf-8', {fatal:true}).decode(bytes);
}

export function evidenceDisclosure(reference, title, location='') {
  return '<details class="details" data-local-evidence-path="'+esc(reference.path)+
    '" data-local-evidence-sha="'+esc(reference.file_sha256)+'"><summary>'+esc(title)+
    '</summary>'+location+'<pre data-local-evidence-content></pre></details>';
}

const mounted = new WeakSet();
export function bindLocalEvidence(container) {
  if (mounted.has(container)) return;
  mounted.add(container);
  container.addEventListener('toggle', async event => {
    const details = event.target;
    if (!details.open || !details.dataset.localEvidencePath || details.dataset.load) return;
    const output = details.querySelector('[data-local-evidence-content]');
    details.dataset.load = 'loading';
    output.textContent = '正在读取冻结的 Lean 证据…';
    try {
      output.textContent = await readEvidence(container.pmrData, details.dataset.localEvidencePath,
                                              details.dataset.localEvidenceSha);
      details.dataset.load = 'loaded';
    } catch {
      output.textContent = '这份 Lean 证据无法读取或与记录的哈希不符。';
      delete details.dataset.load;
    }
  }, true);
}
