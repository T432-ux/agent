import {
  $,
  all,
  screen,
  state,
  t,
  esc,
  icon,
  groupName,
  taskName,
  kind,
  download,
  modal,
  api,
} from './shared.js';
import { probe } from './probe.js';

const dims = {
  Generalization: 'generalization',
  Precision: 'precision',
  'Long-Horizon': 'longHorizon',
  Memory: 'memory',
};
const origin = 'https://robodojo-benchmark.com/leaderboard';
const two = (x) => Number(x).toFixed(2);
const link = (url, text) =>
  `<a href="${esc(url)}" target="_blank" rel="noopener" class="inline-link">${text} ${icon('link', 14)}</a>`;
const base = (k) => k.replace(/_random$/, '');
function tally(list) {
  let passed = 0,
    runs = 0,
    tried = 0;
  for (const [, task] of list) {
    passed += task.old[0];
    runs += task.old[1];
    tried += task.old[1] > 0;
  }
  return { runs, passed, tried };
}
function trialList(name, snapshot, model) {
  const expected = snapshot.models[model].tasks[name];
  const samples = snapshot.evidence.filter((e) => e.task === name);
  const dlg = modal(
    taskName(name),
    `<div class="trial-list"><code>${esc(name)}</code>
    <p>${esc(model)} · ${expected ? `Score ${two(expected[0])} · SR ${two(expected[1])}%` : t('不计入四维', 'Outside the four dimensions')}</p>
    <p class="fine-print">${t('每行按阶段、版本、种子和布局是否已见分开。可以点第六阶段的布局查看记录。', 'Split by stage, build, seed and prior exposure. Click a Stage 6 layout to replay.')}</p>
    ${
      samples
        .map(
          (e) => `<article>
      <div class="panel-head"><b>${esc(e.group)}</b><strong>${e.success} / ${e.n}</strong></div>
      <div class="fine-print">${t('阶段', 'Stage')} ${e.stage} · Seed ${e.seed} · ${e.seen ? t('已见', 'Seen') : t('首次', 'Fresh')} ${e.score === null ? '' : ' · Score ' + two(e.score)}</div>
      <div class="layouts">${e.layouts.map((l) => (e.stage === 6 ? `<a href="#replay/${e.group}.${l}" class="badge blue">L${l} ${icon('play', 10)}</a>` : `<span class="badge">L${l}</span>`)).join('')}</div>
    </article>`,
        )
        .join('') ||
      `<p class="empty">${t('阶段五、六没有这项的原生记录', 'No native Stage 5 or 6 records')}</p>`
    }</div>`,
  );
  all('a', dlg).forEach((a) => (a.onclick = () => dlg.close()));
}

function showDiagnosis() {
  const a = state.data.audit,
    c = a.stage6;
  const names = {
    grounding: t('定位回答或目标集合', 'Grounding or target set'),
    contour: t('候选轮廓与双侧边界', 'Contours and opposing edges'),
    confirmation: t('夹持或落点确认', 'Grasp or surface confirmation'),
    motion: t('运动超时', 'Motion timeout'),
    drift: t('整体偏移', 'Assembly drift'),
  };
  const members = ['held_return', 'held_single', 'held_exchange', 'held_hold', 'held_reject'];
  const counts = (part) => part.join(' / ');
  const steps = ['first_hold_ms', 'decision_ms', 'first_motion_ms']
    .map((name, i) => {
      const value = a.timings[name];
      return `<div><span>${[t('首条保持', 'First hold'), t('判读决策', 'Decision'), t('第一条新运动', 'First motion')][i]}</span><b>${value.median.toFixed(0)} ms · n=${value.n}</b></div>`;
    })
    .join('');
  const dlg = modal(
    t('第六阶段卡在哪里', 'Stage 6 diagnostics'),
    `<section class="prose diag">
    <h3>${t('首次布局的堆叠失败', 'Stacking failures on new layouts')}</h3>
    <p>${state.en ? `Across builds, ${c.first_failed} of ${c.first} first-exposure layouts were incomplete. In ${c.unverified_first_placement} of those, no placement was verified. Click a row to see raw reasons and recordings.` : `跨版本共 ${c.first} 个首次布局，${c.first_failed} 局未完成，其中 ${c.unverified_first_placement} 局没有核验通过一次放置。展开一行可看原始停止原因与回放。`}</p>
    <div class="reason-list">${Object.entries(a.failure_groups)
      .map(
        ([k, ids]) => `<details><summary>
      <span>${names[k]}</span><i><s style="width:${(100 * ids.length) / c.first_failed}%"></s></i>
      <b>${ids.length} / ${c.first_failed}</b> ${icon('chevron', 13)}</summary>
      ${ids.map((id) => `<a href="#replay/${id}"><code>${esc(id)}</code> ${esc(state.data.records.find((r) => r.id === id).reason)} ${icon('play', 11)}</a>`).join('')}
    </details>`,
      )
      .join('')}</div>
    <p class="fine-print">${t('这里按最后记录的停止原因分组。多次改版、材质修复和不同布局混在其中，无法直接归因给视觉模型或控制器。', 'Grouped by recorded stop reason. Builds, material repairs and layouts differ, so this does not isolate causal effects.')}</p>
    <h3>${t('同一批改口要求，哪些真的改善了', 'Matched revisions and new layouts')}</h3>
    <div class="scroll-table"><table class="board-table">
      <thead><tr><th>${t('要求', 'Goal')}</th><th>Crossing</th><th>Clarified</th><th>${t('首次布局', 'Fresh')}</th></tr></thead>
      <tbody>${members.map((k) => `<tr><td>${esc(kind(k))}</td><td>${counts(a.paired_before[k])}</td><td>${counts(a.paired_after[k])}</td><td>${counts(a.new_layouts[k])}</td></tr>`).join('')}</tbody>
    </table></div>
    <p>${t('放回和单件放置各多成功 4 次，完整交换维持 3/4。8 次改善对应 4 种表述，模型的两次回答逐字相同。保持和拒绝另计。', 'Return and single placement gained four successes each. Exchange stayed at 3/4. Both readbacks were identical in all eight gains across four phrasings. Hold and rejection are separate.')}</p>
    <div class="meta-grid">${steps}<div><span>${t('旧命令误发', 'Stale commits')}</span><b>${a.clarified_stale} / 30</b></div></div>
    <p class="fine-print">${t('从接纳改口算起的中位数。记录为空的事件不填零，新运动时间也不代表完成。', 'Medians from revision acceptance. Missing events excluded. First motion does not mean goal reached.')}</p>
    <div class="dialog-foot">
      <button class="small" id="save-audit">${icon('save', 14)} ${t('导出诊断', 'Export audit')}</button>
      <a href="#replay/pair/0">${t('同场对照', 'Matched pairs')} →</a>
      <a href="#replay/clarified-held-27b.24">${t('同色遮挡', 'Occlusion')} →</a>
      <a href="#replay/clarified-held-27b.25">${t('改口成功', 'Revised success')} →</a>
    </div>
    </section>`,
  );
  $('#save-audit', dlg).onclick = () => download(a, 'stage6-audit');
}

function calculate(model) {
  const dlg = modal(
    t('核算本机成绩', 'Check a local run'),
    `<div class="prose">
    <p>${t('只读核算同一策略、同一协议、一个种子的原生首轮结果。泛化每题普通 25 局加随机 25 局，其余每题 50 局。', 'Check first attempts under one policy, protocol and seed. Each Generalization task uses 25 plain and 25 random episodes. Each remaining task uses 50.')}</p>
    <p>${t('模板中的 slot 是该变体的评测顺序，从 0 开始。填写种子、策略包和协议清单的 SHA-256、布局 SHA-256、0/1 成功标记和 0 到 1 的分数。未测行保留空白。', 'Slot is the zero-based evaluation order per variant. Enter the seed, SHA-256 digests of the policy bundle, protocol and layout, binary success and score in [0,1]. Leave untested slots blank.')}</p>
    <p><a class="button small" download="robodojo-sim-agent.csv" href="/work/template.csv">${icon('save', 14)} ${t('下载 1,700 行模板', 'Download 1,700-slot CSV')}</a></p>
    <details class="batch-help"><summary>${t('已有 RoboDojo 原生结果目录？', 'Already have native RoboDojo results?')}</summary>
      <p>${t('在仓库根目录运行下列工具。指定只含首轮结果的目录、布局目录、策略名、种子和两份冻结清单。随后选择新生成的 native.csv。', 'Run the collector from the repository root on first attempts only. Provide the results, layout directory, policy, seed and frozen manifests. Then select the generated native.csv.')}</p>
      <pre>python -B -S scripts/rua_board/collect.py --help</pre>
      <small>docs/agent-rua/workbench/README.md</small>
    </details>
    <label class="csv-input">${t('选择本机 CSV', 'Local CSV')} <input id="run-csv" type="file" accept=".csv,text/csv"></label>
    <div id="calculation" aria-live="polite"></div>
    <p class="fine-print">${t('文件只在本机回环服务内存中处理。此工具检查格式和覆盖，无法验证声明是否真实、提交是否合规。不会上传或发布成绩。', 'Processed in memory on localhost. Checks structure and coverage only. No verification of provenance or eligibility. No external submission.')}</p>
    </div>`,
  );
  const field = $('#run-csv', dlg),
    box = $('#calculation', dlg);
  field.onchange = async () => {
    const file = field.files[0];
    box.textContent = '';
    if (!file) return;
    field.disabled = true;
    try {
      if (file.size > 1200000) throw Error(t('文件过大，限 1.2 MB', 'Maximum file size is 1.2 MB'));
      const result = await api('/work/compare', { csv: await file.text() });
      const gap = result.gaps?.[model];
      const missing = Object.keys(result.missing);
      const signed = (x) => (x > 0 ? '+' : '') + two(x);
      const show = (title, s, k) =>
        `<tr><td>${title}</td><td>${s ? two(s.score) : '—'}</td><td>${s ? two(s.sr) + '%' : '—'}</td><td>${gap ? signed(gap[k].score) : '—'}</td><td>${gap ? signed(gap[k].sr_pp) : '—'}</td></tr>`;
      box.innerHTML = `<h3>${result.observed} / ${result.expected} · ${Object.keys(result.tasks).length} / 34 ${t('整题', 'full tasks')}</h3>
        ${
          missing.length
            ? `<p class="reason">${t('缺少', 'Missing')} ${result.expected - result.observed} ${t('局，暂不计算总分与差距。', 'episodes. No overall score or gap.')}</p>`
            : `<p>${esc(model)} ${t('减去本次本地结果，正数表示落后。', 'minus your local result. Positive gaps mean below the reference.')}</p>`
        }
        <div class="scroll-table"><table class="board-table"><thead><tr><th>${t('维度', 'Dimension')}</th><th>Score</th><th>SR</th><th>Δ Score</th><th>Δ SR (pp)</th></tr></thead>
        <tbody>${Object.keys(dims)
          .map((g) => show(groupName(g), result.dimensions[g], g))
          .join('')}${show(t('汇总', 'Average'), result.average, 'average')}</tbody></table></div>
        <button class="small" id="save-run">${icon('save', 14)} ${t('导出报告和缺失清单', 'Export report and missing slots')}</button>`;
      $('#save-run', box).onclick = () => download(result, 'local-coverage');
    } catch (e) {
      box.textContent = e.message;
    } finally {
      field.disabled = false;
      field.value = '';
    }
  };
}

export function comparison(view) {
  if (view === 'probe') return probe();
  const snapshot = state.data.snapshot;
  const choices = [
    ['HERON-WorldRUA', t('独立榜 · 总分第一', 'Separate · Score')],
    ['KnowinAgent-Uni Lite', t('独立榜 · 成功率第一', 'Separate · SR')],
    ['HexaShell', t('混合榜 · 总分第一', 'Mixed · Score')],
  ];
  let model = choices[0][0],
    filter = 'all',
    query = '';
  const entries = Object.entries(snapshot.tasks);
  const core = entries.filter(([, s]) => s.group !== 'Open');
  const inSix = new Set(
    snapshot.evidence
      .filter((e) => e.stage === 6 && snapshot.tasks[base(e.task)].group !== 'Open')
      .map((e) => base(e.task)),
  );
  const total = tally(core);
  const open = tally(entries.filter(([, s]) => s.group === 'Open'));
  const metric = (label, value, sub, style = '') =>
    `<section class="metric ${style}"><span>${label}</span><strong>${value}</strong><small>${sub}</small></section>`;
  screen.innerHTML = `<div class="page-wrap">
    <div class="page-title"><div><h1>${t('榜单对照', 'Benchmark comparison')}</h1>
      <p>RoboDojo · Sim Agent · ${t('官方快照', 'Official snapshot')} ${esc(snapshot.generated.slice(0, 10))} UTC</p></div>
      <div class="row replay-tools">${link(origin + '?bench=sim', t('查看官方榜', 'Official board'))}
        <button id="export-scores">${icon('save', 15)} ${t('导出数据', 'Snapshot')}</button>
        <button class="primary" id="local-scores">${icon('chart', 15)} ${t('核算本机成绩', 'Check local run')}</button></div></div>
    <div class="rank-filter seg">${choices.map(([name, label], i) => `<button data-model="${i}" class="${i ? '' : 'on'}">${label}</button>`).join('')}</div>
    <div class="metrics panel"></div>
    <div class="score-grid"><section class="panel chart-block">
      <header class="panel-head"><h2>${t('四维成绩', 'Four dimensions')}</h2><span id="model-name"></span></header>
      <div class="scroll-table"><table class="board-table"><thead><tr>
        <th>${t('维度', 'Dimension')}</th><th>Score</th><th>SR</th>
        <th>${t('旧版成功 / 样本', 'Old wins / trials')}</th><th>${t('阶段六涉及题数', 'S6 tasks tried')}</th>
      </tr></thead><tbody id="dim-rows"></tbody></table></div>
      <p class="fine-print">${t('四个维度等权。泛化题同时计普通和随机环境。旧版样本仅展示成功数，批次与覆盖范围不同。', 'Dimensions carry equal weight. Generalization uses plain and random scenes. Historical counts have different coverage.')}</p>
    </section><section class="panel findings">
      <header class="panel-head"><h2>${t('还差多少', 'How far behind?')}</h2>
      <button id="diagnosis" class="link small">${t('查看失败分布', 'Stop reasons')} ${icon('arrow', 14)}</button></header>
      <p>${t('尚无同版全量成绩。第六阶段包含 217 局，其中 136 局是途中干预等专项，20 局是开放任务，余下 61 局集中在堆积木的不同版本和布局。', 'No complete frozen run yet. Stage 6 contains 136 special tests, 20 Open runs and 61 stacking trials across builds.')}</p>
      <div id="pin"></div>
      <a class="inline-link probe-link" href="#scores/probe">${icon('hand', 16)} ${t('独立实验 · 夹爪能及时发现下滑吗', 'Hold probe · Can finger width detect slip in time?')} ${icon('arrow', 15)}</a>
      <p class="fine-print">${t('这些小样本只能定位问题。不能把未测记零，也不能折算成总分差。', 'Small samples are diagnostic. Missing tasks carry no estimate. No overall delta can be computed.')}</p>
    </section></div>
    <section class="panel task-scores">
      <header class="panel-head"><h2>${t('按任务核对', 'Task breakdown')} <small id="n-tasks"></small></h2>
        <div class="row"><select id="dimension" aria-label="Dimension">
        <option value="all">${t('全部维度', 'All dimensions')}</option>
        ${[...Object.keys(dims), 'Open'].map((g) => `<option value="${g}">${groupName(g)}</option>`).join('')}</select>
        <input id="score-query" type="search" placeholder="${t('查找任务…', 'Find a task…')}"></div></header>
      <div class="scroll-table"><table class="board-table full-scores">
        <thead><tr><th>${t('任务', 'Task')}</th><th>${t('维度', 'Dimension')}</th><th>${t('榜首总分', 'Leader score')}</th><th>${t('榜首成功率', 'Leader SR')}</th>
        <th>${t('旧版成功 / 样本', 'Old wins / trials')}</th><th>${t('阶段五、六原生记录', 'Stage 5/6 native')}</th></tr></thead><tbody id="task-rows"></tbody>
      </table></div>
      <p class="fine-print">${t('普通 / 随机分别列出。旧版按基础题合计。开放任务旧版', 'Plain / random displayed separately. Historical counts combine variants. Historical Open')} ${open.passed}/${open.runs}${t('，不计入独立四维榜。小样本批次按种子与是否已见拆分。', ' excluded from the four dimensions. Batches split by seed and exposure.')}</p>
    </section>
    <div class="source-line">${link(origin + '/agent-rule', t('参赛规则', 'Agent rules'))} · ${link(origin + '/protocol?lang=en#agent-track-rules', t('评测协议', 'Protocol'))} · ${link(snapshot.url, t('原始数据', 'Source bundle'))} · ${t('本地数据见仓库的', 'Local files in')} docs/agent-rua/stage{5,6}/episodes.csv</div>
    </div>`;
  function table() {
    const ref = snapshot.models[model];
    const visible = entries.filter(
      ([n, d]) =>
        (filter === 'all' || d.group === filter) &&
        [n, d.title, taskName(n)].join(' ').toLowerCase().includes(query.toLowerCase().trim()),
    );
    $('#n-tasks').textContent = visible.length + ' / ' + entries.length;
    $('#task-rows').innerHTML =
      visible
        .map(([n, d]) => {
          const names = d.random ? [n, n + '_random'] : [n];
          const linkTrial = (k) => {
            const samples = snapshot.evidence.filter((e) => e.task === k);
            if (!samples.length) return '';
            return `<button class="link small" data-inspect="${k}">${d.random ? (k === n ? t('普通', 'Plain') : t('随机', 'Random')) : ''} ${samples.length} ${t('批', 'sets')} ${icon('chevron', 13)}</button>`;
          };
          const sc = (i) =>
            names
              .map((k) => (ref.tasks[k] ? two(ref.tasks[k][i]) + (i ? '%' : '') : '—'))
              .join(' / ');
          return `<tr><td><b>${esc(taskName(n))}</b><code>${esc(n)}</code></td><td>${groupName(d.group)}</td>
        <td>${sc(0)}</td><td>${sc(1)}</td>
        <td>${d.old[1] ? d.old.join(' / ') : '—'}</td><td>${names.map(linkTrial).join('') || '—'}</td></tr>`;
        })
        .join('') || `<tr><td colspan="6">${t('没有匹配的任务', 'No matches')}</td></tr>`;
    all('[data-inspect]').forEach(
      (b) => (b.onclick = () => trialList(b.dataset.inspect, snapshot, model)),
    );
  }
  function update() {
    const ref = snapshot.models[model];
    const avg = ref.dimensions.average;
    $('.metrics').innerHTML =
      metric(t('对照系统', 'Reference'), esc(model) + (ref.starred ? '*' : ''), esc(ref.team)) +
      metric(t('榜首总分', 'Reference score'), two(avg[0]), 'Score / 100', 'main') +
      metric(t('榜首成功率', 'Reference success'), two(avg[1]) + '%', 'SR') +
      metric(
        t('本阶段原生题型', 'Stage 6 native'),
        inSix.size + ' / ' + core.length,
        t('四维基础题覆盖', 'Core task types'),
      ) +
      metric(
        t('Agent-RUA 总分差', 'Overall gap'),
        t('待测', 'Unknown'),
        t('缺少同口径全量记录', 'Full matching run needed'),
        'pending',
      );
    $('#model-name').innerHTML = link(
      origin + '/rollouts/' + encodeURIComponent(ref.slug) + '?bench=sim',
      esc(model) + ' ' + t('逐题', 'rollouts'),
    );
    const bar = (n) => `<div class="bar-stat"><i><s style="width:${n}%"></s></i>${two(n)}</div>`;
    $('#dim-rows').innerHTML =
      Object.entries(dims)
        .map(([g, k]) => {
          const [sc, sr] = ref.dimensions[k],
            set = core.filter(([, s]) => s.group === g),
            old = tally(set);
          return `<tr><td>${groupName(g)}</td><td>${bar(sc)}</td><td>${two(sr)}%</td><td>${old.passed} / ${old.runs}</td>
      <td>${set.filter(([n]) => inSix.has(n)).length} / ${set.length}</td></tr>`;
        })
        .join('') +
      `<tr class="aggregate"><td>${t('汇总', 'Overall')}</td><td>${two(avg[0])}</td><td>${two(avg[1])}%</td>
      <td>${total.passed} / ${total.runs}</td><td>${inSix.size} / ${core.length}</td></tr>`;
    $('#pin').innerHTML =
      (ref.starred
        ? `<p class="reason">${t('带星号的混合榜条目存在规则差异，请单独解读。', 'Starred entry. See the rules differences on the mixed board.')}</p>`
        : '') +
      ['turns-new-27b', 'restored-clutter-27b']
        .map((g) => {
          const e = snapshot.evidence.find((x) => x.group === g && !x.seen);
          return `<button data-pin="${e.task}"><span>${taskName(e.task)}<small>${t('阶段', 'S')} ${e.stage} · ${t('首次布局', 'New layouts')}</small></span>
          <b>${e.success} / ${e.n}</b><small>${t('对照', 'Ref')} ${two(ref.tasks[e.task][1])}%</small>${icon('chevron', 14)}</button>`;
        })
        .join('');
    all('[data-pin]').forEach(
      (el) => (el.onclick = () => trialList(el.dataset.pin, snapshot, model)),
    );
    table();
  }
  all('[data-model]').forEach(
    (el, i) =>
      (el.onclick = () => {
        all('[data-model]').forEach((b, j) => b.classList.toggle('on', i === j));
        model = choices[i][0];
        update();
      }),
  );
  $('#export-scores').onclick = () =>
    download(snapshot, 'robodojo-' + snapshot.generated.slice(0, 10));
  $('#local-scores').onclick = () => calculate(model);
  $('#diagnosis').onclick = showDiagnosis;
  $('#dimension').onchange = (e) => {
    filter = e.target.value;
    table();
  };
  $('#score-query').oninput = (e) => {
    query = e.target.value;
    table();
  };
  update();
}
