import * as h from './common.js';
import {openPhaseTime,phaseClock,phaseDuration,phaseName,verifierNodes,verifierSteps,summarizeNodes} from './node-model.js';

const fmt = new Intl.NumberFormat('zh-CN',{maximumFractionDigits:1});
const diskPercent = new Intl.NumberFormat('zh-CN',{style:'percent',maximumFractionDigits:2});
const buildKinds = new Set(['lean-build','lean-project-build','lean-clean-build']);
const checks = {
  'lean-project-build':'全项目构建',
  'lean-clean-build':'隔离重建',
  'lean-placeholder-scan':'占位符扫描',
  'lean-dependency-audit':'声明类型与公理',
  'lean-kernel-replay':'内核重放'
};
const count = value => Number.isFinite(value) ? fmt.format(value) : '—';
const percent = value => Number.isFinite(value) ? count(value)+'%' : '—';
const esc = h.esc;

function bytes(value) {
  if (!Number.isFinite(value)) return '—';
  const units = ['B','KiB','MiB','GiB','TiB'];
  const unit = value <= 0 ? 0 : Math.min(units.length-1,Math.floor(Math.log(value)/Math.log(1024)));
  return count(value/1024**unit)+' '+units[unit];
}

function elapsed(row) {
  return (Date.parse(row?.ended_at)-Date.parse(row?.started_at))/1000;
}

function accountLabel(account) {
  if (account.mode === 'chatgpt') {
    const plan = account.plan ? ' '+account.plan[0].toUpperCase()+account.plan.slice(1) : '';
    return ['ChatGPT'+plan,account.email].filter(Boolean).join(' · ');
  }
  return ({apiKey:'当前 Codex 的 API Key 账号',apikey:'当前 Codex 的 API Key 账号',
    signed_out:'本机 Codex 待登录',disabled:'问答未启用'})[account.mode] || '暂无法读取登录状态';
}

function metric(title, value, detail='') {
  return `<div><dt>${esc(title)}</dt><dd>${esc(value)}</dd>${detail?'<small>'+esc(detail)+'</small>':''}</div>`;
}

function download(data, path, title) {
  return path ? `<a class="button secondary small" href="${esc(h.fileUrl(data,path,true))}">${esc(title)}</a>` : '';
}

function outputPaths(row) {
  const root = 'commands/'+row.id+'/';
  return {stdout:root+'stdout.txt',stderr:root+'stderr.txt',receipt:root+'receipt.json'};
}

function bar(value, total, label) {
  return total>0 && Number.isFinite(value)
    ? `<progress value="${esc(value)}" max="${esc(total)}" aria-label="${esc(label)}"></progress>` : '';
}

function mathProgress(data) {
  const nodes = verifierNodes(data);
  return {total:summarizeNodes(nodes).mathematical,complete:nodes.filter(node=>node.formal_evidence_complete).length};
}

function progressHTML(data, view, coverage, {paused, unavailable}) {
  const metrics = data.role_data.phase_metrics;
  const steps = new Map((metrics?.steps || []).map(step => [step.step,step]));
  const jobs = paused || unavailable ? [] : (view?.jobs || []), evidence = view?.evidence, archived = evidence?.build;
  const active = jobs.findLast(job=>buildKinds.has(job.kind));
  const lake = active ? active.build : archived?.lake;
  const modules = active ? active.modules : archived?.modules;
  const fixedTotal = modules?.total || evidence?.project?.module_count;
  const ratio = modules?.total > 0 && Number.isFinite(modules.completed) ? modules.completed*100/modules.total : null;
  const time = active ? active.elapsed_seconds : elapsed(archived);
  const remaining = Number.isFinite(active?.build?.eta_seconds) ?
    '预计还需 '+phaseDuration(active.build.eta_seconds) : active ? '等待进度样本估算剩余时间' : '';
  const activity = view?.activity || data.run.activity;
  const execution = h.executionIndicator(activity,{
    commandRunning:jobs.length>0,loading:!view,paused,unavailable
  });
  const line = view?.events?.at(-1);
  const latest = line?.time || activity?.updated_at || data.run.updated_at;
  const hasPhaseTime = Number.isFinite(metrics?.elapsed_seconds);
  const recordedSpan = (Date.parse(latest)-Date.parse(data.run.created_at))/1000;
  const basis = modules?.basis === 'coverage' ? '检查覆盖记录' : modules ? '构建日志记录' : '冻结 Lean 源码';
  const status = data.assessment?.strict_formalization_complete === true ? '形式化已验收' :
    '形式化待验收';
  return `<div class="monitor-run-summary">
    <div class="monitor-summary-top">
      <div>${execution}<span class="monitor-acceptance">${status}</span></div>
      <small>最近事件 ${h.date(latest)}</small>
    </div>
    <div class="monitor-compile-progress">
      <div><span>项目模块</span><strong>${fixedTotal?count(modules?.completed)+' / '+count(fixedTotal):'—'}</strong>
        <small>${ratio!==null?percent(ratio)+' · ':''}${basis}</small></div>
      ${bar(modules?.completed,fixedTotal,'项目模块编译进度')}
    </div>
    <dl class="monitor-summary-metrics">
      <div><dt>Lake 作业</dt><dd>${lake?count(lake.completed)+' / '+count(lake.total):'—'}</dd>
        ${bar(lake?.completed,lake?.total,'Lake 编译作业')}<small>含依赖与构建任务</small></div>
      ${metric(active?'本次构建已用':'记录的构建用时',phaseDuration(time),remaining)}
      ${metric('形式化验收',coverage.total?count(coverage.complete)+' / '+count(coverage.total):'待清点','按论文数学项')}
      ${metric(hasPhaseTime?'已记录阶段用时':'任务记录跨度',
        phaseDuration(hasPhaseTime?metrics.elapsed_seconds:recordedSpan))}
    </dl>
    <ol class="monitor-stages" aria-label="核验阶段">${Object.entries(verifierSteps).map(([number,title])=>{
      const step = steps.get(Number(number));
      const clock=step?.open_since?openPhaseTime(step,view?.phase_clock||phaseClock(data),
        {paused,unavailable:unavailable||!jobs.length}):null;
      const status=clock?.executing?'active':step?.intervals?.length?'recorded':'waiting';
      const detail=clock?(Number.isFinite(clock.seconds)?clock.label+' · '+phaseDuration(clock.seconds):clock.label):
        phaseDuration(step?.elapsed_seconds);
      return `<li class="${status}"><strong><b>${number}</b> ${esc(title)}</strong><span>${esc(detail)}</span></li>`;
    }).join('')}</ol>
  </div>`;
}

function projectUsage(view) {
  const archive = view.evidence?.build || (!view.evidence?.project &&
    view.commands?.find(row=>buildKinds.has(row.kind)));
  const processes = view.machine_origin==='live' ? view.jobs.map(job=>job.resources) :
    view.machine_origin==='archived' ? [archive?.resource_sample?.process] : [];
  const summed = field => {
    const values = processes.map(process=>process?.[field]);
    return values.every(value=>Number.isFinite(value)&&value>=0)
      ? values.reduce((total,value)=>total+value,0) : null;
  };
  const cpu = summed('cpu_percent'), cores = view.machine.environment?.logical_cpus;
  return {cpu:cpu===null ? null : cores>0 ? cpu/cores : cpu===0 ? 0 : null,
    memory:summed('memory_bytes')};
}

function resourceSplit(label, used, capacity, project, format, {
  otherLabel='其他程序', projectTitle='当前核验任务的受监控进程', formatProject=format
}={}) {
  if (!Number.isFinite(used) || !Number.isFinite(capacity) || capacity<=0 || used<0 || used>capacity) return '';
  const share = value => value*100/capacity;
  const ready = Number.isFinite(project) && project>=0 && project<=used;
  const other = ready ? used-project : used;
  const projectText = ready ? formatProject(project) : '';
  const unavailable = Number.isFinite(project) ? '分项暂不可用' : '分项待采样';
  const parts = ready ? otherLabel+' '+format(other)+'，本项目 '+projectText : unavailable;
  return `<div class="monitor-resource-split">
    <div class="monitor-resource-track" role="meter" aria-label="${esc(label)}占用" aria-valuemin="0"
      aria-valuemax="100" aria-valuenow="${share(used)}" aria-valuetext="${esc('合计 '+format(used)+'，'+parts)}">
      <span class="monitor-resource-segment ${ready?'other':'unknown'}" style="width:${share(other)}%"></span>
      ${ready?`<span class="monitor-resource-segment project" style="width:${share(project)}%"></span>`:''}
    </div>
    <div class="monitor-resource-legend">
      ${ready?`<span class="other">${esc(otherLabel)} ${esc(format(other))}</span>
        <span class="project" title="${esc(projectTitle)}">本项目 ${esc(projectText)}</span>`:
        '<span>'+unavailable+'</span>'}
    </div></div>`;
}

function resourceCard(label, value, hint, gauge) {
  return `<div class="monitor-resource"><span>${esc(label)}</span><strong>${esc(value)}</strong>
    ${gauge}<small>${esc(hint)}</small></div>`;
}

function machineHTML(view) {
  if (!view?.machine) return h.empty(view?'本机资源暂未采集。':'正在读取资源采样…');
  const {machine,peak_rss_bytes:peak} = view;
  const {environment,memory,io} = machine;
  const storage = view.workspace_storage || machine.storage;
  const amount = row => row ? bytes(row.used_bytes)+' / '+bytes(row.total_bytes) : '—';
  const origin = {live:'执行时采样',archived:'已归档的构建采样',host:'本机当前 · 此任务无构建采样'}[view.machine_origin];
  const notation = {host:'本机磁盘',process:'命令磁盘',filesystem:'工作区磁盘'}[io?.scope] || '磁盘';
  const rate = speed => Number.isFinite(speed) ? bytes(speed)+'/s' : '未采集';
  const usage = projectUsage(view);
  return `<div class="monitor-machine-top"><span>${esc(origin)} · ${h.date(machine.sampled_at)}</span>
    <span>${esc(environment?.os || '系统未记录')}</span></div>
    <div class="monitor-resource-grid">
      ${resourceCard('主机 CPU',percent(machine.cpu_percent),
        count(environment?.logical_cpus)+' 逻辑核心 · I/O 等待 '+percent(machine.io_wait_percent),
        resourceSplit('主机 CPU',machine.cpu_percent,100,usage.cpu,percent))}
      ${resourceCard('主机内存',amount(memory),
        memory?bytes(memory.available_bytes)+(memory.estimated_available?' 估计可用':' 可用')+
          ' · 按 RSS 估算分项':'未采样',resourceSplit('主机内存',memory?.used_bytes,memory?.total_bytes,usage.memory,bytes))}
      ${resourceCard('工作区存储',amount(storage),
        storage?bytes(storage.available_bytes)+' 可用'+(view.workspace_storage?' · 当前磁盘':''):'未采样',
        resourceSplit('工作区存储',storage?.used_bytes,storage?.total_bytes,storage?.project_bytes,bytes,{
          otherLabel:'其他占用',projectTitle:'当前核验任务目录的磁盘分配量估算',
          formatProject:value=>{
            const share = value/storage.total_bytes;
            return bytes(value)+' · '+(share>0&&share<0.0001?'<0.01%':diskPercent.format(share));
          }
        }))}
    </div>
    <dl class="monitor-machine-extra">
      ${metric('进程 RSS 峰值（采样）',Number.isFinite(peak)?bytes(peak):'未记录')}
      ${metric('平均负载 · 1 / 5 / 15 分钟',machine.load_average?.map(count).join(' / ') || '—')}
      ${metric(notation+'读取',rate(io?.read_bytes_per_second))}
      ${metric(notation+'写入',rate(io?.write_bytes_per_second))}
      ${metric('系统运行时长',phaseDuration(machine.uptime_seconds))}
    </dl>`;
}

function jobHTML(job) {
  const stat = job.resources, build = job.build;
  const files = stat?.lean_targets || [];
  return `<article class="monitor-job" data-job="${esc(job.id)}"><header>
    <h4>${esc(phaseName(job.kind))}</h4><span class="gate-value good">运行中</span></header>
    <dl class="monitor-job-metrics">
      ${metric('已用时',phaseDuration(job.elapsed_seconds))}
      ${metric('进程 CPU',stat?percent(stat.cpu_percent):'未采样')}
      ${metric('进程内存 RSS',stat?h.size(stat.memory_bytes):'未采样')}
      ${build?metric('Lake 作业',count(build.completed)+' / '+count(build.total)) : ''}
    </dl>
    ${files.length ? `<div class="monitor-current-files"><strong>${buildKinds.has(job.kind)?'正在编译':'正在处理的 Lean 文件'}</strong>
      <ul>${files.map(file=>'<li><code>'+esc(file)+'</code></li>').join('')}</ul></div>` : ''}
    ${build?.last_completed?'<p class="note">最近完成 <code>'+esc(build.last_completed)+'</code></p>':''}
    </article>`;
}

function resultStatus(row) {
  return row.exit_code===0?['good','命令成功']:['bad','退出码 '+row.exit_code];
}

function resultHTML(rows, total) {
  if (!rows.length) return h.empty('尚无已保存的执行回执。');
  return `<div class="monitor-results">${rows.map(row=>{
    const [tone,label] = resultStatus(row);
    return `<div class="monitor-result"><div><strong>${esc(phaseName(row.kind))}</strong>
      <small>${h.date(row.ended_at||row.started_at)} · ${phaseDuration(elapsed(row))}</small></div>
      <span class="gate-value ${tone}">${esc(label)}</span>
      <button class="button secondary small" type="button" data-monitor-command="${esc(row.id)}">查看输出</button></div>`;
  }).join('')}</div>${total>rows.length?'<p class="note">显示当前核验及近期执行 · 共 '+count(total)+' 条回执</p>':''}`;
}

function checkHTML(evidence, data) {
  if (!evidence) return h.empty('正在读取核验记录…');
  const statuses = {passed:'通过',failed:'有异常',changed:'输入已变更',recorded:'已记录',partial:'部分覆盖'};
  const source = evidence.source;
  const details = row => {
    if (!row) return '';
    if (row.modules && typeof row.modules==='object') return count(row.modules.completed)+' / '+count(row.modules.total)+' 个项目模块';
    if (Number.isFinite(row.found)) return count(row.files)+' 个文件 · '+count(row.found)+' 个占位符或公理标记';
    if (Array.isArray(row.axioms)) return count(row.declarations)+' 条类型 · '+count(row.outside_standard_axioms)+' 个非标准公理'+
      (row.axioms.length?' · '+row.axioms.join(', '):'');
    if (Number.isFinite(row.modules)) return count(row.modules)+' 个项目模块 · '+count(row.declarations)+' 条已重放 · '+count(row.skipped)+' 条跳过';
    return '';
  };
  const entries = Object.entries(checks).filter(([kind])=>kind!=='lean-project-build'||evidence.checks[kind]||
    !evidence.checks['lean-clean-build']).map(([kind,label])=>[label,evidence.checks[kind]]);
  entries.unshift(['原文哈希完整性',{state:source.verified_files===source.total_files?'passed':'failed',
    description:count(source.verified_files)+' / '+count(source.total_files)+' 个冻结文件'}]);
  const report = data.role_data;
  const actions = report.current_is_exported ? [
    [report.html,'核验报告'],[report.lean_zip,'Lean 源码 ZIP'],[report.acceptance_path,'验收记录']
  ].filter(([path])=>path && data.files.some(file=>file.path===path))
    .map(([path,title])=>h.fileButton(path,title)).join('') : '';
  return `<ul class="monitor-checks">${entries.map(([label,row])=>{
    const tone = {passed:'good',failed:'bad',changed:'warn',partial:'warn'}[row?.state]||'';
    return `<li><strong>${esc(label)}</strong><span class="gate-value ${tone}">${statuses[row?.state]||'未记录'}</span>
      <small>${esc(row?.description||details(row))}</small>
      ${row?.command?'<button class="text-action" type="button" data-monitor-command="'+esc(row.command)+'">日志</button>':''}</li>`;
  }).join('')}</ul><div class="flex monitor-evidence-links">${actions}</div>`;
}

function environmentHTML(evidence, data, machine, origin) {
  if (!evidence) return h.empty('正在读取冻结版本…');
  const env = evidence.environment, build = evidence.build;
  const source = evidence.source;
  const pinLinks = [[env.toolchain_path,'工具链文件'],[env.manifest_path,'依赖清单'],[data.role_data.reproduction_path,'复现说明']]
    .map(([path,name])=>download(data,path,name)).join('');
  const machineLabel = origin==='archived'||origin==='live' ?
    [machine?.environment?.os,machine?.environment?.logical_cpus ? count(machine.environment.logical_cpus)+' 逻辑核心' : '',
      machine?.memory ? bytes(machine.memory.total_bytes) : ''].filter(Boolean).join(' · ') : '';
  return `<dl class="monitor-environment">
    ${metric('Lean 工具链',env.toolchain||'未记录')}
    ${metric('Mathlib 修订',env.mathlib_revision||'未记录')}
    ${metric('构建机器',machineLabel||'未保存采样')}
    ${metric('编译结束时间',h.date(build?.ended_at))}
    ${metric('冻结原文',count(source.total_files)+' 个文件 · '+bytes(source.bytes))}
  </dl>
  ${build ? `<div class="monitor-command-preview"><span>构建命令</span>
    <code>${esc(build.argv.args.join(' '))}${build.argv.more?' …（另有 '+build.argv.more+' 个参数）':''}</code>
    ${download(data,outputPaths(build).receipt,'完整回执')}</div>`:''}
  <div class="flex monitor-evidence-links">${pinLinks}
    ${source.files.map(path=>download(data,path,path.split('/').at(-1))).join('')}</div>
  <details class="monitor-hashes"><summary>版本哈希</summary><dl>
    ${metric('原文快照 SHA-256',source.sha256)}
    ${evidence.project?metric('Lean 项目快照 SHA-256',evidence.project.sha256):''}
  </dl></details>`;
}

function timelineHTML(events) {
  const labels = {created:'创建任务',command_finished:'完成命令',checkpoint_saved:'保存检查点',exported:'导出成果',
    review_saved:'保存审查', 'lean-checks_saved':'保存全项目检查记录','lean-check-plan_saved':'冻结构建计划',
    'verifier-acceptance_saved':'保存验收记录'};
  return events.slice(-25).reverse().map(event=>{
    const details = event.details || {};
    const message = event.action==='live_progress' ? phaseName(details.phase)+' · '+(details.message||'').slice(0,320)
      : event.action==='command_finished' ? phaseName(details.kind)+' · 退出码 '+details.exit_code
      : labels[event.action]||event.action;
    return `<li><time>${h.date(event.time)}</time><span>${esc(message)}</span></li>`;
  }).join('');
}

export function mountRuntimeMonitor(container, snapshot, read, isPaused) {
  const endpoint = '/api/runs/'+encodeURIComponent(snapshot.run.key);
  container.innerHTML = `<section class="runtime-monitor">
    <header class="monitor-title"><h2>运行监控</h2><a class="button secondary small" data-tab="research"
      href="${esc(h.readerHref(snapshot,{tab:'research'}))}">返回核验阅读</a></header>
    <div data-monitor-progress></div>
    <section class="panel monitor-section"><div class="panel-body"><h3>验证机器</h3><div data-monitor-machine></div></div></section>
    <section class="panel monitor-section" id="monitor-output"><div class="panel-body">
      <div class="monitor-section-head"><h3>编译与核验日志</h3><small data-monitor-stamp role="status"></small></div>
      <div class="monitor-current" data-monitor-jobs></div>
      <div class="monitor-log-bar"><label for="monitor-select">命令</label><select id="monitor-select"></select>
        <div class="flex" data-monitor-log-links></div></div>
      <pre class="monitor-log" tabindex="0" aria-label="最新命令输出"></pre>
    </div></section>
    <section class="panel monitor-section"><div class="panel-body"><h3>核验结果</h3><div data-monitor-checks></div></div></section>
    <section class="panel monitor-section"><div class="panel-body"><h3>复现环境与源文件</h3><div data-monitor-environment></div>
      <div class="monitor-account"><span>网页问答额度</span><strong data-monitor-account>正在读取本机 Codex…</strong>
        <button class="button secondary small" type="button" data-account-refresh>刷新账号</button>
        <a data-account-usage hidden href="https://chatgpt.com/codex/settings/usage" target="_blank" rel="noopener noreferrer">用量 ↗</a>
      </div></div></section>
    <details class="compact-details monitor-timeline"><summary>执行回执</summary><div data-monitor-results></div></details>
    <details class="compact-details monitor-timeline"><summary>时间线</summary><ol data-monitor-events></ol></details></section>`;

  const find = selector => container.querySelector(selector);
  const log = find('.monitor-log'), selector = find('#monitor-select');
  const stamp = find('[data-monitor-stamp]');
  const request = new AbortController();
  let data = snapshot, view = null, stop = false, unavailable = false, timer, pinnedCommand = null, logId, loadedArchive;
  let fetchingLog = null;
  let coverage = mathProgress(data);
  function setHTML(name, html) {
    const element = find('[data-monitor-'+name+']');
    if (element.pmrMarkup !== html) {
      element.innerHTML = html;
      element.pmrMarkup = html;
    }
  }
  function setLog(text, id) {
    if(logId===id&&log.textContent===text)return;
    const same = logId === id, top = log.scrollTop;
    const atEnd = log.scrollHeight-log.clientHeight-top<=6;
    if (log.textContent !== text) log.textContent = text;
    logId = id;
    log.scrollTop = same&&!atEnd?top:log.scrollHeight;
  }
  function logText(row) {
    return [row.stdout,row.stderr?'【stderr】\n'+row.stderr:''].filter(Boolean).join('\n')||'暂无命令输出。';
  }

  async function updateLog() {
    const running = view?.jobs || [], archived = view?.commands || [];
    const available = [...running,...archived];
    const row = available.find(item=>item.id===pinnedCommand) ||
      running.findLast(job=>buildKinds.has(job.kind)) || running.at(-1) ||
      archived.find(item=>item.id===view?.evidence?.build?.id) || archived[0];
    const options = available.map(item=>`<option value="${esc(item.id)}">${esc(phaseName(item.kind))} ·
      ${item.ended_at?h.date(item.ended_at):'运行中'}</option>`).join('');
    if (selector.pmrMarkup!==options) {
      selector.innerHTML = options || '<option>暂无执行记录</option>';
      selector.pmrMarkup = options;
    }
    selector.disabled = !row;
    if (row) selector.value = row.id;
    const paths = row&&outputPaths(row);
    setHTML('log-links',row?.ended_at?download(data,paths.stdout,'完整输出')+
      download(data,paths.stderr,'错误输出')+download(data,paths.receipt,'回执'):'');
    if (!row || !row.ended_at) {
      fetchingLog?.abort();
      setLog(row?logText(row):'等待命令输出…',row?.id);
      return;
    }
    if (loadedArchive?.id === row.id) {
      setLog(loadedArchive.text,row.id);
      return;
    }
    if (fetchingLog?.id === row.id) return;
    fetchingLog?.abort();
    const load = new AbortController();
    load.id = row.id;
    fetchingLog = load;
    const query = new URLSearchParams({command:row.id});
    setLog('正在读取已保存的日志…',row.id);
    try {
      const archived = await read(endpoint+'/monitor-log?'+query,{signal:load.signal});
      if (stop || fetchingLog!==load || selector.value!==row.id) return;
      loadedArchive = {id:row.id,text:logText(archived)};
      setLog(loadedArchive.text,row.id);
    } catch (error) {
      if (!stop && !load.signal.aborted && selector.value===row.id) setLog('日志暂时不可用，请检查执行回执。',row.id);
    } finally {
      if (fetchingLog===load) fetchingLog = null;
    }
  }

  function paint() {
    const evidence = !view?.snapshot || view.snapshot===data.snapshot ? view?.evidence : null;
    setHTML('progress',progressHTML(data,view,coverage,{paused:isPaused(),unavailable}));
    setHTML('machine',machineHTML(view));
    setHTML('jobs',!isPaused()&&!unavailable&&view?.jobs.length ? view.jobs.map(jobHTML).join('')+
      '<p class="note">进程 CPU 以单个逻辑核心的 100% 为单位。</p>' : '');
    setHTML('checks',checkHTML(evidence,data));
    setHTML('environment',environmentHTML(evidence,data,view?.machine,view?.machine_origin));
    setHTML('results',resultHTML(view?.commands || [],view?.command_count || 0));
    setHTML('events',timelineHTML(view?.events || snapshot.events));
    updateLog();
  }
  container.pmrUpdateMonitor = next => {
    if (next.snapshot !== data.snapshot) coverage = mathProgress(next);
    data = next;
    paint();
  };
  container.pmrStopMonitor = () => {
    stop = true;
    clearTimeout(timer);
    request.abort();
    fetchingLog?.abort();
  };
  selector.addEventListener('change',()=>{
    pinnedCommand = selector.value;
    updateLog();
  });
  container.addEventListener('click',event=>{
    const button = event.target.closest('[data-monitor-command]');
    if (!button) return;
    pinnedCommand = button.dataset.monitorCommand;
    updateLog();
    find('#monitor-output').scrollIntoView({block:'start'});
    selector.focus({preventScroll:true});
  });
  async function loadAccount() {
    const button = find('[data-account-refresh]');
    button.disabled = true;
    try {
      const account = await read('/api/verifier-ai/account',{signal:request.signal});
      find('[data-monitor-account]').textContent = accountLabel(account);
      find('[data-account-usage]').hidden = account.mode !== 'chatgpt';
    } catch (error) {
      if (!stop) find('[data-monitor-account]').textContent = '登录状态暂未读到';
    } finally {
      button.disabled = false;
    }
  }
  find('[data-account-refresh]').addEventListener('click',loadAccount);
  async function refresh() {
    if (stop || !container.isConnected) return;
    try {
      if (isPaused()) {paint();return;}
      if (document.hidden) return;
      const next = await read(endpoint+'/monitor',{signal:request.signal});
      if (stop || !container.isConnected) return;
      view = next;
      unavailable = false;
      stamp.textContent = view.jobs.length ? view.jobs.length+' 条命令 · '+h.date(view.sampled_at) :
        view.commands.length ? '已保存的日志' : '等待命令';
      paint();
    } catch (error) {
      if (!stop) {
        unavailable = true;
        stamp.textContent = '采样暂不可用';
        paint();
      }
    } finally {
      if (!stop && container.isConnected) timer = setTimeout(refresh,1700);
    }
  }
  paint();
  loadAccount();
  refresh();
}
