import {
  $,
  all,
  screen,
  state,
  t,
  esc,
  icon,
  api,
  toast,
  issue,
  groupName,
  taskName,
  phase,
  video,
  frameLink,
  prettyDetail,
} from './shared.js';
import { help } from './main.js';
import { taskBrief } from './briefs.js';

let group,
  selected,
  layout = 0,
  seed = 0,
  random = false,
  machine = 'auto';
const colors = {
  orange: ['#fc9534', '#d36a21', '#ffa64e'],
  green: ['#45bf8a', '#18875c', '#74d2a2'],
  blue: ['#4280e8', '#205abc', '#77abff'],
  purple: ['#a879e8', '#7652b0', '#cab1ff'],
  yellow: ['#ffc43d', '#cd8f15', '#ffe08a'],
};

function graphic(spec, large = false) {
  const [a, b, c] = colors[spec.pick],
    [d, e, f] = colors[spec.tray];
  const cube =
    spec.pick === 'green'
      ? `<path d="M10 20v16a14 7 0 0 0 28 0V20" fill="${b}"/><path d="M10 20v16a14 7 0 0 0 19 6V19Z" fill="${a}"/><ellipse cx="24" cy="20" rx="14" ry="7" fill="${c}"/>`
      : `<path d="M8 21l16 8v16L8 37z" fill="${a}"/><path d="M40 21l-16 8v16l16-8z" fill="${b}"/><path d="M8 21l16-8 16 8-16 8z" fill="${c}"/>`;
  return `<svg viewBox="0 0 110 58" aria-hidden="true" class="${large ? 'illustration' : 'thumb-art'}"><ellipse cx="25" cy="41" rx="19" ry="6" fill="#132957" opacity=".08"/><ellipse cx="81" cy="43" rx="24" ry="7" fill="#132957" opacity=".08"/>
    ${cube}<path d="M45 29h9m-3-3 3 3-3 3" stroke="#94a4bb" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" fill="none"/>
    <path d="m59 30 22 11 22-11v8L81 49 59 38z" fill="${e}"/><path d="m59 30 22 11v8L59 38z" fill="${d}"/>
    <path d="m59 30 22-11 22 11-22 11z" fill="${f}"/><path d="m65 30 16-8 16 8-16 8z" fill="${e}"/><path d="m68 32 13-6.5L94 32l-13 6z" fill="${d}"/></svg>`;
}

const practiceName = (spec) => (state.en ? `${spec.pick} → ${spec.tray}` : spec.title);
const taskList = () => state.data.snapshot.tasks;
const groups = ['Generalization', 'Memory', 'Precision', 'Long-Horizon', 'Open'];
const names = (group) =>
  group === 'Practice'
    ? Object.keys(state.data.tasks)
    : Object.keys(taskList()).filter((k) => taskList()[k].group === group);
export function lobby(arg) {
  let disposed = false;
  const tasks = taskList(),
    local = state.data.tasks,
    data = state.data;
  const key = new URLSearchParams(location.search).get('task');
  if (['Practice', ...groups].includes(arg)) group = arg;
  else if (key && Object.hasOwn(tasks, key)) {
    selected = key;
    group = tasks[key].group;
  }
  if (!group || !names(group).length) group = 'Generalization';
  if (!names(group).includes(selected))
    selected = group === 'Generalization' ? 'stack_blocks' : names(group)[0];
  screen.innerHTML = `<div class="page-wrap">
    <div class="page-title"><div><h1>${t('任务大厅', 'Task lobby')}</h1><p>${t('选择任务和场景，在操作台观察、编程并验证动作。', 'Choose a scene, inspect the cameras and run code to verify a manipulation.')}</p></div>
      <div class="row entry-links">
      ${state.native ? `<a href="/sky/" class="inline-link">SkyRUA ${t('原版大厅', 'lobby')} ${icon('link', 14)}</a>` : ''}
      <div class="seg tabs" id="sources">
        <button id="dojo">${icon('box')} RoboDojo <small>42</small></button>
        <button id="local">${icon('terminal')} ${t('本地练习', 'Practice')} <small>${Object.keys(local).length}</small></button>
      </div></div></div>
    <div class="lobby-grid">
      <section class="panel picker"><div id="categories"></div><div id="choices"></div><div id="params"></div></section>
      <aside class="panel detail">
        <nav class="side-tabs"><button id="details" class="on">${t('任务说明', 'The task')}</button><button id="opened">${t('运行中', 'Running')} <span class="count" id="numrun">0</span></button></nav>
        <div id="description"></div><div id="runs" hidden></div>
      </aside>
    </div>
    <div class="section-label"><h2>${t('第六阶段回放', 'Stage 6 replays')}</h2><a href="#replay">${t('全部', 'All')} ${data.records.length} ${t('局', 'episodes')} ${icon('chevron', 15)}</a></div>
    <section class="highlight">${[
      'clarified-held-27b.25',
      'clarified-held-27b.24',
      'clarified-held-27b.20',
    ]
      .map((id) => data.records.find((r) => r.id === id))
      .filter((r) => r?.views.length)
      .map(frameLink)
      .join('')}</section>
  </div>`;
  const isLocal = () => group === 'Practice';
  const variant = () => selected + (random && group === 'Generalization' ? '_random' : '');
  let listing = [],
    machines = [];
  function maxLayout() {
    if (isLocal()) return 49;
    const item = state.native?.tasks?.[variant()];
    if (!item) return -1;
    return (item.layouts?.[seed] || 0) - 1;
  }
  function renderChoices() {
    $('#local').classList.toggle('on', isLocal());
    $('#dojo').classList.toggle('on', !isLocal());
    $('#categories').className = isLocal() ? 'practice-title' : 'cats';
    $('#categories').innerHTML = isLocal()
      ? `<div><h2>${t('桌面抓放', 'Tabletop placement')}</h2><p>${t('单夹爪 · 三路相机 · 即时物理仿真', 'Single gripper · Three cameras · Live physics')}</p></div><span class="badge good">MuJoCo</span>`
      : groups
          .map(
            (g) =>
              `<button class="${g === group ? 'on' : ''}" data-group="${g}">${groupName(g)} <small>${names(g).length}</small></button>`,
          )
          .join('');
    all('[data-group]').forEach((btn) => (btn.onclick = () => switchTo(btn.dataset.group)));
    $('#choices').className = isLocal() ? 'practice-grid' : 'task-grid';
    $('#choices').innerHTML = names(group)
      .map(
        (n) => `<button data-job="${n}" class="choice" aria-pressed="${n === selected}">
      ${isLocal() ? graphic(local[n]) : ''}
      <b>${esc(isLocal() ? practiceName(local[n]) : taskName(n))}</b><small>${esc(n)}</small>
      <i>${icon('check', 13)}</i></button>`,
      )
      .join('');
    if (!names(group).length) $('#choices').innerHTML = `<p class="empty">${esc(data.notice)}</p>`;
    all('[data-job]').forEach(
      (b) =>
        (b.onclick = () => {
          selected = b.dataset.job;
          renderChoices();
          side(false);
        }),
    );
    config();
    describe();
  }
  function switchTo(g) {
    group = g;
    selected = g === 'Generalization' ? 'stack_blocks' : names(g)[0];
    seed = layout = 0;
    random = false;
    history.replaceState(null, '', `#home/${g}`);
    renderChoices();
    side(false);
  }
  $('#local').onclick = () => switchTo('Practice');
  $('#dojo').onclick = () => switchTo('Generalization');
  function config() {
    const target = $('#params');
    if (!selected) {
      target.innerHTML = '';
      return;
    }
    const offline = !isLocal() && !state.native;
    const max = maxLayout();
    const scene =
      group === 'Generalization'
        ? `<div class="field"><span>${t('场景', 'Scene')}</span><div class="seg"><button id="plain" class="${random ? '' : 'on'}">${t('普通', 'Plain')}</button><button id="rnd" class="${random ? 'on' : ''}">${t('随机', 'Random')}</button></div></div>`
        : '';
    const bindScene = () => {
      if (!scene) return;
      $('#plain').onclick = () => {
        random = false;
        config();
        describe();
      };
      $('#rnd').onclick = () => {
        random = true;
        config();
        describe();
      };
    };
    if (offline) {
      target.innerHTML = `<div class="offline">${scene}<div>${icon('info', 16)}<span>${t('RoboDojo 未连接，可查任务与判分。', 'Catalog only · simulation offline.')}</span></div><button id="connect-link" class="link">${t('连接指南', 'Setup')} ${icon('chevron', 14)}</button></div>
        <div class="launch"><button id="try" class="primary">${icon('play')} ${t('进入本地练习', 'Try local practice')}</button>
        <a class="button" href="#replay">${icon('film')} ${t('查看实验回放', 'View replays')}</a></div>`;
      $('#connect-link').onclick = () => help('connect');
      $('#try').onclick = () => switchTo('Practice');
      bindScene();
      return;
    }
    layout = Math.max(0, Math.min(layout, max));
    const label = (s, v) => `<div class="field"><span>${s}</span>${v}</div>`;
    const seeds = [0, 1, 2]
      .map((n) => `<button data-seed="${n}" ${n === seed ? 'class="on"' : ''}>${n}</button>`)
      .join('');
    const count = max > 0 ? `<small>0 – ${max}</small>` : '';
    target.innerHTML = `<div class="fields">
      ${scene}
      ${label(t('种子', 'Seed'), `<div class="seg">${seeds}</div>`)}
      ${label(t('布局', 'Layout'), `<div class="counter"><button id="minus" aria-label="−">${icon('minus', 14)}</button><input type="number" id="layout" min="0" max="${max}" value="${layout}" aria-label="Layout"><button id="plus" aria-label="+">${icon('plus', 14)}</button></div>${count}`)}
      ${!isLocal() && machines.length > 1 ? label(t('主机', 'Machine'), `<select id="machine"><option value="auto">Auto</option>${machines.map((m) => `<option ${machine === m.name ? 'selected' : ''}>${esc(m.name)}</option>`).join('')}</select>`) : ''}
    </div>
    ${max < 0 ? `<p class="warn-text">${t('后端没有此任务或该种子的布局，请切换种子或任务。', 'No layout available for this task and seed.')}</p>` : ''}
    <div class="launch">
      <button class="primary" id="begin" ${max < 0 ? 'disabled' : ''}>${icon('play')} ${t('开始任务', 'Start task')}</button>
      <button id="pair" ${layout >= max ? 'disabled' : ''}>${icon('columns')} ${t('双栏并行', 'Side by side')}</button></div>`;
    all('[data-seed]').forEach(
      (b) =>
        (b.onclick = () => {
          seed = Number(b.dataset.seed);
          config();
        }),
    );
    const change = (v) => {
      layout = Math.max(0, Math.min(max, Math.trunc(Number(v) || 0)));
      config();
    };
    $('#minus').onclick = () => change(layout - 1);
    $('#plus').onclick = () => change(layout + 1);
    $('#layout').onchange = (e) => change(e.target.value);
    $('#minus').disabled = layout <= 0;
    $('#plus').disabled = layout >= max;
    if ($('#machine')) $('#machine').onchange = (e) => (machine = e.target.value);
    bindScene();
    $('#begin').onclick = () => start(1);
    $('#pair').onclick = () => start(2);
  }
  let pending = false;
  async function start(count) {
    if (pending) return;
    pending = true;
    all('.launch button').forEach((b) => (b.disabled = true));
    try {
      if (isLocal()) {
        const { ids } = await api('/work/start', { task: selected, seed, layout, count });
        if (!disposed) location.hash = 'work/' + ids.join(',');
      } else {
        const out = await api('/api/start', { task: variant(), seed, layout, count, machine });
        if (disposed) return;
        if (out.runs.length < count) {
          toast(out.note || t('资源不足，只启动了一局', 'Only one slot available'));
          await refresh();
          side(true);
          return;
        }
        location.href =
          count === 2
            ? '/two/?left=' +
              encodeURIComponent(out.runs[0].name) +
              '&right=' +
              encodeURIComponent(out.runs[1].name)
            : out.url;
      }
    } catch (e) {
      issue(e);
    } finally {
      pending = false;
      if (!disposed) config();
    }
  }
  async function describe() {
    if (!selected) {
      $('#description').textContent = data.notice;
      return;
    }
    const n = variant(),
      localTask = local[selected],
      info = tasks[selected];
    const box = $('#description');
    box.scrollTop = 0;
    const media = data.records.filter((r) => r.task === n && r.views.includes('head'));
    const movie =
      media.find((r) => r.native === '1' && r.kind === 'native') ||
      media.find((r) => r.id === 'clarified-held-27b.25') ||
      media[0];
    const content = isLocal() ? localTask : random && info.random ? info.random : info;
    const detail = () =>
      isLocal()
        ? `<h3>${t('练习目标', 'Goal')}</h3>
        <p>${esc(t(content.words, `Place the ${content.pick} object in the ${content.tray} tray, open the gripper and return home.`))}</p>
        <h3>${t('本地判分', 'Local scoring')}</h3>
        <div class="rule">${t('50 分 · 正确放稳，其他物体未被推离原位。', '50 · Correct placement, other pieces undisturbed.')}</div>
        <div class="rule">${t('100 分 · 满足以上条件，夹爪张开并回位。', '100 · Also release the gripper and return home.')}</div>
        <p class="muted">${t('仅供本地练习，成绩不计入 RoboDojo。', 'Practice only. No RoboDojo score is assigned.')}</p>`
        : taskBrief(selected, content.detail);
    box.innerHTML = `<div class="detail-name"><div><h2>${esc(isLocal() ? practiceName(content) : taskName(n))}</h2><code>${esc(n)}</code></div><span class="badge">${icon('clock', 14)} ${content.steps} ${t('步', 'steps')}</span></div>
      ${
        isLocal()
          ? `<div class="practice-art">${graphic(content, true)}</div>`
          : movie
            ? `<a href="#replay/${movie.id}" class="teaser">
         <video src="${video(movie)}#t=0.4" preload="auto" muted playsinline></video>
         <span>${icon('play', 13)} ${t('第六阶段 · 查看回放', 'Stage 6 · Replay')}</span></a>`
            : ''
      }
      <div id="sheet-text" class="prose">${detail()}</div>`;
    if (!isLocal() && state.native?.tasks?.[n]) {
      try {
        const item = await api('/api/task?name=' + encodeURIComponent(n));
        if (
          !disposed &&
          n === variant() &&
          item.description &&
          item.description.trim() !== content.detail.trim()
        ) {
          $('#sheet-text').innerHTML = prettyDetail(item.description);
        }
      } catch (e) {
        issue(e);
      }
    }
  }
  function side(runs) {
    $('#details').classList.toggle('on', !runs);
    $('#opened').classList.toggle('on', runs);
    $('#description').hidden = runs;
    $('#runs').hidden = !runs;
    if (runs) refresh();
  }
  $('#details').onclick = () => side(false);
  $('#opened').onclick = () => side(true);
  async function refresh() {
    try {
      const sessions = await api('/work/list');
      let remote = [];
      if (state.native) {
        const status = await api('/api/runs');
        remote = status.runs;
        if (
          JSON.stringify(status.machines?.map((m) => m.name)) !==
          JSON.stringify(machines.map((m) => m.name))
        ) {
          machines = status.machines || [];
          if (!disposed && !isLocal()) config();
        }
      }
      if (disposed) return;
      listing = [...sessions, ...remote];
      const done = (r) => ['over', 'closed', 'failed', 'stopped'].includes(r.phase);
      $('#numrun').textContent = listing.filter((r) => !done(r)).length;
      if ($('#runs').hidden) return;
      $('#runs').innerHTML =
        (state.native
          ? `<a class="button" href="/sky/">SkyRUA · ${t('资源与对局管理', 'Resource manager')} ${icon('link')}</a>`
          : '') +
        (listing.length
          ? listing
              .map(
                (
                  r,
                  i,
                ) => `<div class="run-item"><div><b>${esc(r.id ? practiceName(local[r.task]) : taskName(r.task))}</b>
          <small>${esc(r.machine || 'MuJoCo')} · S${r.seed} / L${r.layout} · ${esc(phase(r.phase))}</small></div>
          <a href="${r.id ? '#work/' + r.id : esc(r.url)}" class="button small">${t('进入', 'Open')}</a>
          ${done(r) ? '' : `<button class="small" data-close="${i}">${t('关闭', 'Close')}</button>`}</div>`,
              )
              .join('')
          : `<p class="empty">${t('还没有对局，开始任务后会显示在这里。', 'Start an episode and it will appear here.')}</p>`);
      all('[data-close]').forEach(
        (btn) =>
          (btn.onclick = async () => {
            const r = listing[Number(btn.dataset.close)];
            if (
              !confirm(
                t('结束这一局并释放资源？本次不判分。', 'Close this episode without judging?'),
              )
            )
              return;
            await api(r.id ? '/work/' + r.id + '/close' : r.url + 'api/stop', {});
            refresh();
          }),
      );
    } catch (e) {
      if (!disposed) issue(e);
    }
  }
  renderChoices();
  refresh();
  if (arg === 'runs') side(true);
  const timer = setInterval(refresh, 6000);
  return () => {
    disposed = true;
    clearInterval(timer);
  };
}
