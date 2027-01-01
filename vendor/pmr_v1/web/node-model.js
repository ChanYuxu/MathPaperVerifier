// Pure view models: execution observations never promote a mathematical verdict.
export const nodeStates = {
  verified: ['证据完整', '#16836e'], formalized: ['已形式化，待验收', '#26878d'],
  pending: ['待处理', '#8190a6'], needs_work: ['需复核', '#b77b26'],
  refuted: ['已反驳', '#c35361'], blocked: ['依赖阻塞', '#b78029'],
  excluded: ['范围外', '#9299a5'], context: ['背景材料', '#8c91a2'],
  external: ['报告外依赖', '#b67d35'], candidate: ['已有书面证明候选', '#7860b0']
};
export const phaseNames = {
  'source-reading': '阅读原文', 'source-fidelity': '原文对应审查', translation: '陈述翻译',
  proof: '证明构建', 'independent-review': '独立审查', integration: '整合',
  'lean-build': 'Lean 构建', 'lean-type': '类型检查', 'lean-axioms': '公理审计',
  'lean-trust': '信任检查', 'lean-clean-build': '干净构建',
  'lean-kernel-replay': '内核重放', 'lean-project-build': '项目构建',
  'lean-dependency-audit': '依赖审计', 'lean-placeholder-scan': '占位符检查'
};
export const phaseName = phase => phaseNames[phase] || phase || '未记录阶段';
export const verifierSteps = {
  1:'接收与冻结', 2:'清点与依赖图', 3:'定义与陈述', 4:'证明形式化',
  5:'检查与复核', 6:'验收', 7:'交付'
};
export function phaseDuration(seconds){
  if(!Number.isFinite(seconds))return '未记录';
  if(seconds>0&&seconds<1)return '不足 1 秒';
  const whole=Math.floor(seconds);
  const hours=Math.floor(whole/3600), minutes=Math.floor(whole/60)%60;
  return [hours&&hours+' 小时',minutes&&minutes+' 分钟',whole%60+' 秒'].filter(Boolean).join(' ');
}
export function phaseClock(data){
  const activity=data.run.activity;
  return data.role_data.phase_clock??{observed_at:activity?.updated_at,
    executing:Boolean(activity?.executing&&!activity.stale)};
}
export function openPhaseTime(step, clock, {offline=false, paused=false, unavailable=false}={}){
  if(offline)return {label:'截至归档',seconds:step.running_seconds};
  const start=Date.parse(step.open_since), observed=Date.parse(clock?.observed_at);
  const seconds=observed>=start?(observed-start)/1000:null;
  const executing=seconds!==null&&clock.executing&&!paused&&!unavailable;
  return {label:executing?'计时中':seconds!==null?'截至最近活动':'等待活动记录',seconds,executing};
}
export function proofState(node) {
  const value = node.original_proof;
  return (value && typeof value === 'object' ? value.status || value.classification : value) || 'unresolved';
}
export function isContext(node) {
  // A copied assessment cannot reclassify an operative theorem as background.
  return ['context', 'background', 'citation', 'question', 'open_problem'].includes(node.kind);
}
export function strictAssessmentSupported(assessment) {
  return assessment.strict_formalization_complete === true && assessment.machine_paper_correctness_supported === true &&
    ['blockers','formalization_blockers','paper_proof_blockers','conditional_dependencies'].every(key =>
      assessment[key] == null || (Array.isArray(assessment[key]) && assessment[key].length === 0));
}
function sourceCorrespondenceComplete(node, statements) {
  const text = value => typeof value === 'string' && Boolean(value.trim());
  const spans = statements?.[node.id];
  const registered = text(node.source_excerpt_sha256) && Array.isArray(spans) && spans.some(span =>
    span?.file_sha256 === node.source_sha256 && span.sha256 === node.source_excerpt_sha256 && text(span.text));
  return text(node.source_locator) && text(node.source_sha256) && (text(node.statement) || registered) &&
    node.statement_fidelity === 'passed' && node.model_fidelity === 'passed';
}
export function paperProofSupported(assessment,nodes,statements) {
  const math = nodes.filter(node => !node.context), blockers = assessment.paper_proof_blockers;
  return assessment.machine_paper_correctness_supported === true &&
    (blockers == null || (Array.isArray(blockers) && blockers.length === 0)) && math.length > 0 &&
    math.every(node => sourceCorrespondenceComplete(node,statements) && node.formal_status !== 'refuted' && !['major_gap','invalid'].includes(proofState(node)) &&
      (node.kind === 'definition' || ['faithful','minor_completion'].includes(proofState(node))));
}
export function activityLabel(activity) {
  if (!activity) return '无实时进度';
  if (activity.stale) return '记录已过期';
  if (activity.executing) return '正在执行';
  return ({running: '最近报告', waiting: '等待', completed: '步骤结束', failed: '执行失败'})[activity.state] || '未观察到活动';
}
export function verifierVerdict(data, {execution, strict=false, paperSupported=false}={}) {
  const {role_data:role, assessment={}, run} = data;
  const outcome = role.acceptance_status ?? (role.current_is_exported ? role.delivery?.status : undefined);
  const review = assessment.manuscript_review ?? role.manuscript_review;
  const findings = Object.keys(review?.confirmed_findings || {}).length;
  if (!run.synthetic && (findings || outcome === 'completed_with_findings')) {
    return {state:'findings', label:'发现错误 · 未通过',
      detail:findings ? '已确认 '+findings+' 项原稿问题' : '验收记录确认原稿有问题'};
  }
  if (!run.synthetic && (outcome === 'accepted' || outcome == null && strict && paperSupported)) {
    return {state:'passed', label:'核验已通过', detail:'当前版本的核验范围已通过验收'};
  }
  if (!data.offline && execution === 'running') {
    const building = ['lean-build','lean-project-build','lean-clean-build'].includes(run.activity?.phase);
    return {state:'checking', label:building ? '正在编译验证' : '正在执行核验', detail:'收到当前任务的命令心跳'};
  }
  if (!data.offline && execution === 'failed') {
    const label = run.activity?.source === 'process' ? '核验命令失败' : '核验遇到问题';
    return {state:'failed', label, detail:run.activity?.message || label};
  }
  if (outcome === 'interim' || strict) {
    const pending = review?.pending?.length;
    return {state:'pending', label:'待整体验收', detail:pending ? '还有 '+pending+' 项待核查' : '当前版本已有阶段核验结果'};
  }
  return {state:'pending', label:'待核验', detail:data.offline ? '归档时尚待核验' : '当前版本的核验证据待齐备'};
}
export function verifierNodes(data) {
  const a = data.assessment || {}, activity = data.role_data.node_activity?.nodes || {};
  const statements = data.role_data.source_evidence?.statements;
  const input = data.role_data.report?.nodes;
  const records = Array.isArray(input) ? input : input == null ? [] : [null];
  const nodes = records.map((raw,index) => {
    const object = raw && typeof raw === 'object' && !Array.isArray(raw);
    const validId = object && typeof raw.id === 'string' && raw.id.trim();
    const node = object ? {...raw} : {statement:'原始节点记录格式不完整；需核对来源。',kind:'assertion'};
    if (!validId) node.id = 'UNRESOLVED-RECORD-'+(index+1);
    const listsComplete = ['dependencies','context_dependencies','lean_declarations','axioms'].every(key =>
      !Object.hasOwn(node,key) || (Array.isArray(node[key]) && node[key].every(value => typeof value === 'string' && value.trim())));
    const recordComplete = Boolean(validId && listsComplete);
    const context = isContext(node), written = proofState(node);
    const formalStatusComplete = (node.kind === 'definition' ? ['proved','defined'] : ['proved']).includes(node.formal_status);
    const formalComplete = !data.run?.synthetic && !context && data.role_data.current_is_exported === true &&
      a.node_checks?.[node.id]?.evidence_complete === true && a.node_checks?.[node.id]?.proof_required !== false &&
      !(a.node_checks?.[node.id]?.blockers?.length) &&
      recordComplete && sourceCorrespondenceComplete(node,statements) && formalStatusComplete;
    const knownProofError = ['major_gap', 'invalid'].includes(written);
    const badFidelity = [node.statement_fidelity, node.model_fidelity].some(x => ['failed', 'rejected', 'invalid'].includes(x));
    const complete = formalComplete && !knownProofError && !badFidelity &&
      (node.kind === 'definition' || ['faithful', 'minor_completion'].includes(written));
    let state = context ? 'context' : 'pending';
    if (!context) {
      if (node.formal_status === 'refuted') state = 'refuted';
      else if (node.formal_status === 'dependency_blocked') state = 'blocked';
      else if (node.formal_status === 'out_of_scope') state = 'excluded';
      else if (!recordComplete || knownProofError || badFidelity) state = 'needs_work';
      else if (complete) state = 'verified';
      else if (['proved', 'defined'].includes(node.formal_status)) state = 'formalized';
    }
    const live = activity[node.id] || null;
    return {...node, record_issue:recordComplete?'':'节点记录尚不完整；请核对来源与声明清单。',context, proof_state: written, machine_complete: complete, formal_evidence_complete: formalComplete,
      state_key: state, state_label: nodeStates[state][0], activity: live,
      active: Boolean(live && !live.stale && ['running', 'waiting'].includes(live.state)),
      checks: [
        {label: '陈述', state: node.statement_fidelity || 'unresolved'},
        {label: '模型', state: node.model_fidelity || 'unresolved'},
        {label: '书面证明', state: context && written === 'unresolved' ? 'not_required' : written},
        {label: 'Lean', state: node.formal_status || 'unresolved'},
        {label: '形式化验收', state: context ? 'not_required' : formalComplete ? 'passed' : 'unresolved'}
      ]};
  });
  // A copied positive summary cannot supply a missing or circular proof premise.
  const byId = new Map(), duplicates = new Set(), active = new Set(), checked = new Map();
  for (const node of nodes) {if (byId.has(node.id)) duplicates.add(node.id); else byId.set(node.id,node);}
  function accepted(id) {
    if (checked.has(id)) return checked.get(id);
    const node = byId.get(id);
    if (!node?.machine_complete || node.context || duplicates.has(id) || active.has(id)) return false;
    if (node.dependencies != null && !Array.isArray(node.dependencies)) return false;
    active.add(id);
    const complete = (node.dependencies || []).every(dependency => typeof dependency === 'string' && accepted(dependency));
    active.delete(id); checked.set(id,complete); return complete;
  }
  const completed = new Map(nodes.map(node => [node.id,accepted(node.id)]));
  for (const node of nodes) if (node.machine_complete && !completed.get(node.id)) {
    node.machine_complete = false; node.state_key = 'blocked'; node.state_label = nodeStates.blocked[0];
  }
  return nodes;
}
export function summarizeNodes(nodes) {
  const math = nodes.filter(n => !n.context), count = key => nodes.filter(n => n.state_key === key).length;
  return {total: nodes.length, mathematical: math.length, context: nodes.length - math.length,
    verified: count('verified'), formalized: math.filter(n => ['proved', 'defined'].includes(n.formal_status)).length,
    pending: math.filter(n => !n.machine_complete && n.state_key !== 'excluded').length,
    executing: nodes.filter(n => n.activity?.executing && !n.activity.stale).length,
    reported: nodes.filter(n => n.active && !n.activity?.executing).length,
    stale: nodes.filter(n => n.activity?.stale).length,
    execution_failed: nodes.filter(n => n.activity?.state === 'failed').length,
    refuted: count('refuted'), blocked: count('blocked')};
}

export function graphData(input) {
  const nodes = [], byId = new Map(), duplicates = [];
  for (const raw of input) {
    if (typeof raw.id !== 'string' || !raw.id) continue;
    if (byId.has(raw.id)) { duplicates.push(raw.id); continue; }
    const node = {...raw, dependencies: Array.isArray(raw.dependencies) ? [...new Set(raw.dependencies.filter(x => typeof x === 'string'))] : [],
      context_dependencies: Array.isArray(raw.context_dependencies) ? [...new Set(raw.context_dependencies.filter(x => typeof x === 'string'))] : []};
    nodes.push(node); byId.set(node.id, node);
  }
  const original = [...nodes], edges = [];
  for (const node of original) {
    for (const [kind, ids] of [['proof', node.dependencies], ['context', node.context_dependencies]]) {
      for (const from of ids) {
        if (!byId.has(from)) {
          const placeholder = {id: from, kind: 'external', statement: '依赖已被引用，但当前报告没有提供此节点。',
            state_key: 'external', state_label: nodeStates.external[0], dependencies: [], context_dependencies: [], external: true};
          nodes.push(placeholder); byId.set(from, placeholder);
        }
        const indirect=kind==='proof'&&Array.isArray(node.indirect_dependencies)&&node.indirect_dependencies.includes(from);
        edges.push(indirect?{from,to:node.id,kind,indirect:true}:{from,to:node.id,kind});
      }
    }
  }
  return {nodes, byId, edges, duplicates};
}

export function relations(graph, selected) {
  const ancestors = new Set(), descendants = new Set();
  function walk(id, backwards, found) {
    const queue = [id];
    while (queue.length) {
      const current = queue.shift();
      for (const edge of graph.edges) {
        if (edge.kind !== 'proof' || (backwards ? edge.to : edge.from) !== current) continue;
        const next = backwards ? edge.from : edge.to;
        if (next !== id && !found.has(next)) { found.add(next); queue.push(next); }
      }
    }
  }
  walk(selected, true, ancestors); walk(selected, false, descendants);
  return {ancestors, descendants};
}

export function layoutGraph(graph, direction = 'LR') {
  // Strongly connected components make cycles explicit instead of hiding edges.
  const adjacency = new Map(graph.nodes.map(n => [n.id, []]));
  graph.edges.filter(e => e.kind === 'proof').forEach(e => adjacency.get(e.from).push(e.to));
  let index = 0;
  const indexes = new Map(), low = new Map(), stack = [], onStack = new Set(), components = [];
  function visit(id) {
    indexes.set(id, index); low.set(id, index++); stack.push(id); onStack.add(id);
    for (const next of adjacency.get(id)) {
      if (!indexes.has(next)) { visit(next); low.set(id, Math.min(low.get(id), low.get(next))); }
      else if (onStack.has(next)) low.set(id, Math.min(low.get(id), indexes.get(next)));
    }
    if (low.get(id) === indexes.get(id)) {
      const component = []; let next;
      do {next = stack.pop(); onStack.delete(next); component.push(next);} while (next !== id);
      components.push(component);
    }
  }
  graph.nodes.forEach(n => {if (!indexes.has(n.id)) visit(n.id);});
  const owner = new Map(), cyclic = new Set();
  components.forEach((ids, i) => {
    ids.forEach(id => owner.set(id, i));
    if (ids.length > 1 || adjacency.get(ids[0]).includes(ids[0])) ids.forEach(id => cyclic.add(id));
  });
  const deps = components.map(() => new Set()), ranks = new Map();
  graph.edges.filter(e => e.kind === 'proof').forEach(e => {if (owner.get(e.from) !== owner.get(e.to)) deps[owner.get(e.to)].add(owner.get(e.from));});
  function rank(i) {if (!ranks.has(i)) ranks.set(i, deps[i].size ? 1 + Math.max(...[...deps[i]].map(rank)) : 0); return ranks.get(i);}
  const layers = new Map(), stable = new Map(graph.nodes.map((n, i) => [n.id, i]));
  for (const n of graph.nodes) {const level = rank(owner.get(n.id)); if (!layers.has(level)) layers.set(level, []); layers.get(level).push(n.id);}
  const levels = [...layers.keys()].sort((a, b) => a - b), order = new Map();
  const updateOrder = () => layers.forEach(ids => ids.forEach((id, i) => order.set(id, i)));
  updateOrder();
  for (let sweep = 0; sweep < 4; sweep++) {
    for (const level of sweep % 2 ? [...levels].reverse() : levels) {
      const score = id => {
        const neighbors = graph.edges.filter(e => e.kind === 'proof' && (sweep % 2 ? e.from === id : e.to === id))
          .map(e => order.get(sweep % 2 ? e.to : e.from));
        return neighbors.length ? neighbors.reduce((a, b) => a + b, 0) / neighbors.length : order.get(id);
      };
      const scores = new Map(layers.get(level).map(id => [id, score(id)]));
      layers.get(level).sort((a, b) => scores.get(a) - scores.get(b) || stable.get(a) - stable.get(b)); updateOrder();
    }
  }
  const w = 224, h = 82, cross = direction === 'LR' ? h + 26 : w + 34,
    step = direction === 'LR' ? w + 92 : h + 72,
    maxRows = Math.max(1, ...[...layers.values()].map(ids => ids.length)), positions = new Map();
  layers.forEach((ids, level) => ids.forEach((id, row) => {
    const along = 40 + level * step, across = 40 + (maxRows - ids.length) * cross / 2 + row * cross;
    positions.set(id, {x: direction === 'LR' ? along : across, y: direction === 'LR' ? across : along, w, h});
  }));
  const width = Math.max(400, ...[...positions.values()].map(p => p.x + w + 40)),
    height = Math.max(200, ...[...positions.values()].map(p => p.y + h + 40));
  return {positions, width, height, cyclic, components:owner, direction};
}
