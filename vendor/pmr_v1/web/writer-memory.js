import {date, disclosure, esc} from './common.js';

const stageName = {
  abstract: '摘要', introduction: '引言', 'section-title': '章节标题',
  'section-opening': '章节导语', preliminaries: '预备知识', proof: '证明',
  references: '参考文献', conclusion: '结论', body: '正文',
};
const statusName = {active: '生效', candidate: '相似案例', revoked: '已撤销'};

function location(fragment) {
  return '<span class="muted" title="SHA-256 ' + esc(fragment.sha256) + '">' + esc(fragment.file + ':' + fragment.line) + '</span>';
}

function example(item) {
  return '<details class="details"><summary>' + esc(item.manuscript + ' · ' + item.id) + '</summary>' +
    '<p>' + esc(item.author_source) + '</p><div class="writer-memory-examples">' +
    '<div><strong>改前</strong>' + location(item.before) + '<pre>' + esc(item.before.text || '（空）') + '</pre></div>' +
    '<div><strong>作者改后</strong>' + location(item.after) + '<pre>' + esc(item.after.text) + '</pre></div>' +
    '</div></details>';
}

function preference(row) {
  const scope = [stageName[row.stage] || row.stage, row.scope.genre, row.scope.venue, row.scope.manuscript].filter(Boolean);
  const usage = row.uses.map(use => '<li><strong>' + esc(use.manuscript) + '</strong> · ' +
    esc(use.run_id + ' · ' + (stageName[use.stage] || use.stage)) +
    '<div>' + esc(use.basis) + '</div><small class="muted" title="SHA-256 ' + esc(use.subject_sha256) + '">' +
    esc(use.subject + ' · 记忆版本 ' + use.revision) + '</small></li>').join('');
  const history = row.history.map(item => '<li>' + esc(item.time + ' · ' +
    (item.action === 'revoked' ? '撤销' : '学习自 ' + item.edit_id)) + '</li>').join('');
  return '<article class="research-action"><div class="writer-memory-title"><strong>' + esc(row.instruction) + '</strong>' +
    '<span class="pill">' + esc(statusName[row.status] || row.status) + '</span></div>' +
    '<div class="muted">' + esc(scope.join(' · ')) + '</div><p>适用条件 ' + esc(row.when) + '</p>' +
    '<div class="muted">来源 ' + row.examples.length + ' 项 · 实际采用 ' + row.uses.length + ' 次</div>' +
    row.examples.map(example).join('') +
    (usage ? '<details class="details"><summary>采用记录</summary><ul>' + usage + '</ul></details>' : '') +
    '<details class="details"><summary>变更记录</summary><ul>' + history + '</ul></details>' +
    (row.status === 'revoked' ? '' : '<button type="button" class="button secondary small" data-revoke-memory="' +
      esc(row.id) + '">撤销这条偏好</button>') + '</article>';
}

function maintenanceSummary(maintenance) {
  if (!maintenance) return '';
  const last = maintenance.batches.at(-1);
  const progress = '<p class="note">下次记忆整理 ' + esc(maintenance.papers_since_review) +
    ' / ' + esc(maintenance.papers_per_review) + ' 篇新论文已完成</p>';
  if (!last) return progress;
  const papers = last.papers.map(paper => '<li>' + esc(paper.title + ' · ' + paper.paper_id) + '</li>').join('');
  const similar = last.similar_preferences.length ? '<ul>' + last.similar_preferences.map(ids =>
    '<li>' + esc(ids.join(' · ')) + '</li>').join('') + '</ul>' : '';
  const missing = last.missing_sources.length ? '<ul>' + last.missing_sources.map(source =>
    '<li class="writer-memory-path">' + esc(source.preference + ' · ' + source.file) + '</li>').join('') + '</ul>' : '';
  return progress + '<details class="details"><summary>上次记忆整理 · ' + esc(date(last.time)) + '</summary>' +
    '<ul>' + papers + '</ul><p>复核 ' + esc(last.preferences_reviewed) + ' 条偏好，合并 ' +
    esc(last.duplicate_examples.length) + ' 个重复案例。</p>' +
    (similar ? '<p>适用条件相近的偏好</p>' + similar : '') + (missing ? '<p>待补的来源路径</p>' + missing : '') + '</details>';
}

export function writerMemoryPanel() {
  return disclosure('作者长期记忆', '<div data-writer-memory>正在加载偏好…</div>', 'writer-author-memory');
}

export function bindWriterMemory(container) {
  const panel = container.querySelector('#writer-author-memory');
  const body = panel?.querySelector('[data-writer-memory]');
  if (!body) return;
  let request = 0;

  function show(profile) {
    if (!body.isConnected) return;
    body.innerHTML = '<div class="muted">偏好记录版本 ' + esc(profile.revision) + '</div>' +
      maintenanceSummary(profile.maintenance) +
      (profile.preferences.length ? profile.preferences.map(preference).join('') :
        '<p class="note">等待带有作者来源的 TeX 改稿记录。</p>');
    for (const button of body.querySelectorAll('[data-revoke-memory]')) {
      button.addEventListener('click', async () => {
        button.disabled = true;
        await read('/api/writer-memory/revoke', {
          method: 'POST', headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({preference: button.dataset.revokeMemory}),
        });
      });
    }
  }

  async function read(url = '/api/writer-memory', options) {
    const ticket = ++request;
    try {
      const response = await fetch(url, options);
      const profile = await response.json();
      if (!response.ok) throw new Error(profile.error || '长期记忆请求失败');
      if (ticket === request) show(profile);
    } catch (error) {
      if (ticket === request && body.isConnected) body.textContent = error.message;
    }
  }

  panel.addEventListener('toggle', () => { if (panel.open) read(); });
  panel.refreshAuthorMemory = () => { if (panel.open) read(); };
  if (panel.open) read();
}
