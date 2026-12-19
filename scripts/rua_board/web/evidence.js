import {
  $,
  all,
  screen,
  state,
  t,
  esc,
  icon,
  api,
  issue,
  toast,
  modal,
  camName,
  phase,
  kind,
  taskName,
  download,
  badge,
  video,
} from './shared.js';
import { pairs } from './pairs.js';
export { comparison } from './scores.js';

const FPS = 25;
const outcome = (r) => r.strict === '1';
const unique = (arr) => Array.from(new Set(arr));
const option = (v, s) => `<option value="${esc(v)}">${esc(s)}</option>`;
const pairGroups = ['crossing-held-27b', 'clarified-held-27b'];
let lastFilter = {};

function rows(records, current, modalEl) {
  const list = $('#match-list', modalEl);
  const controls = all('[data-filter]', modalEl);
  const show = () => {
    const filtered = records.filter(
      (r) =>
        (!lastFilter.task || r.task === lastFilter.task) &&
        (!lastFilter.group || r.group === lastFilter.group) &&
        (!lastFilter.outcome || (lastFilter.outcome === 'pass' ? outcome(r) : !outcome(r))) &&
        (!lastFilter.exposure || r.seen === lastFilter.exposure) &&
        (!lastFilter.q ||
          [r.id, r.caption, r.words, r.task, r.reason, kind(r.kind), r.kind, taskName(r.task)]
            .join(' ')
            .toLowerCase()
            .includes(lastFilter.q.toLowerCase().trim())),
    );
    $('#matches', modalEl).textContent = filtered.length + ' / ' + records.length;
    list.innerHTML =
      filtered
        .map(
          (
            r,
          ) => `<a class="archive-item" href="#replay/${r.id}" ${current === r.id ? 'aria-current="true"' : ''}>
      <span><b>${esc(taskName(r.task))} · ${esc(kind(r.kind))}</b><small>S${r.seed} / L${r.layout} · ${esc(r.group)}</small></span>
      <span>${esc(r.caption || r.words || r.reason || r.terminal)}</span>
      <small>${r.seen === '1' ? t('见过', 'Seen') : t('首次', 'Fresh')}</small>
      ${badge(outcome(r))}</a>`,
        )
        .join('') || `<p class="empty">${t('没有匹配的实验', 'No matches')}</p>`;
    all('a', list).forEach((a) => (a.onclick = () => modalEl.close()));
    list.scrollTop = 0;
  };
  controls.forEach((el) => {
    el.value = lastFilter[el.dataset.filter] ?? '';
    el.oninput = () => {
      lastFilter[el.dataset.filter] = el.value;
      show();
    };
  });
  $('#reset-filter', modalEl).onclick = () => {
    lastFilter = {};
    controls.forEach((e) => (e.value = ''));
    show();
  };
  show();
  controls[0].focus();
}
function browse(records, r) {
  const dlg = modal(
    t('第六阶段实验', 'Stage 6 archive'),
    `<div class="archive-search">
    <input type="search" data-filter="q" placeholder="${t('搜索指令、布局编号、失败原因…', 'Search instructions, ID or reason…')}">
    <button id="reset-filter">${t('重置', 'Reset')}</button><b id="matches"></b>
    </div><div class="archive-filters">
    <select data-filter="task">${option('', t('全部任务', 'All tasks'))}${unique(
      records.map((x) => x.task),
    )
      .map((k) => option(k, taskName(k)))
      .join('')}</select>
    <select data-filter="group">${option('', t('全部批次', 'All batches'))}${unique(
      records.map((x) => x.group),
    )
      .map((k) => option(k, k))
      .join('')}</select>
    <select data-filter="outcome">${option('', t('全部结果', 'All results'))}${option('pass', t('通过', 'Pass'))}${option('fail', t('未通过', 'Failed'))}</select>
    <select data-filter="exposure">${option('', t('所有布局', 'All layouts'))}${option('0', t('首次', 'Fresh'))}${option('1', t('见过', 'Seen'))}</select>
    </div><div id="match-list"></div>`,
  );
  dlg.classList.add('wide');
  rows(records, r.id, dlg);
}
function details(r, records) {
  const m = r.timing,
    changed = r.kind !== 'native';
  const alt = records.find(
    (x) =>
      pairGroups.includes(r.group) &&
      pairGroups.includes(x.group) &&
      x.group !== r.group &&
      r.layout_sha256 === x.layout_sha256 &&
      r.words === x.words,
  );
  const line = (title, v) => `<div><span>${title}</span><b>${esc(v || '—')}</b></div>`;
  const ms = (v) => (v ? Number(v).toFixed(0) + ' ms' : '—');
  return `<section class="audit-block">
    <div class="panel-head"><h2>${esc(kind(r.kind))}</h2>${badge(outcome(r), t('严格验收通过', 'Strict pass'), t('验收未通过', 'Strict fail'))}</div>
    <p class="request">${esc(r.words || r.requirement || r.kind)}</p>
    <div class="meta-grid">${line(t('原任务分数', 'Native score'), (+r.native_score * 100).toFixed(1) + '/100')}
      ${line(t('原任务成功', 'Native success'), r.native === '1' ? t('是', 'Yes') : t('否', 'No'))}
      ${line(t('已提交命令', 'Commands'), r.commands)}${line(t('观测帧', 'Observations'), r.observations)}
      ${
        m
          ? line(t('旧指令误发', 'Stale commits'), m.stale ?? m.stale_commits) +
            line(t('首次保持', 'First hold'), ms(m.first_hold_ms)) +
            line(t('改口决策', 'Decision'), ms(m.decision_ms)) +
            line(t('新动作', 'New motion'), ms(m.first_motion_ms || m.first_new_motion_ms))
          : ''
      }
    </div>
    ${changed ? `<p class="fine-print">${t('验收依据变更后的要求。原任务仍按开局指令计分，不能用作改口成功率。', 'The revised goal is checked independently. The native score still grades the initial goal.')}</p>` : ''}
    ${r.caption ? `<p class="case-note">${esc(r.caption)}</p>` : ''}
    ${r.reason || r.violations ? `<p class="reason">${esc(unique([r.reason, r.violations].filter(Boolean)).join(' · '))}</p>` : ''}
    ${alt ? `<a class="paired" href="#replay/${alt.id}">${icon('columns', 15)} ${t('同布局同指令', 'Matched run')} · ${esc(alt.group)} ${badge(outcome(alt))} ${icon('arrow', 14)}</a>` : ''}
    </section>`;
}
function joints(point) {
  if (!point)
    return `<p class="fine-print">${t('仅有末帧观测，没有对应的新动作。', 'Final observation only. No next action.')}</p>`;
  const row = (name, values, offset) =>
    `<tr><th>${name}</th>${Array.from({ length: 7 }, (_, j) => `<td>${values?.[offset + j]?.toFixed(3) ?? '—'}</td>`).join('')}</tr>`;
  const when = (value) => (value == null ? '—' : (value / 1000).toFixed(3) + ' s');
  return `<div class="timing-stages">
    <div>${t('观测', 'Observed')}<b>${when(point.observed_ms)}</b></div>
    <div>${t('提交', 'Committed')}<b>${when(point.committed_ms)}</b></div>
    <div>${t('执行回执', 'Returned')}<b>${when(point.applied_ms)}</b></div>
    </div><div class="scroll-table"><table class="joint-table"><thead><tr><th></th>${[1, 2, 3, 4, 5, 6].map((j) => `<th>J${j}</th>`).join('')}<th>EE</th></tr></thead><tbody>
    ${[0, 7].map((i, j) => row((j ? 'R' : 'L') + t(' 实测', ' obs'), point.actual, i) + row((j ? 'R' : 'L') + t(' 提议', ' plan'), point.proposed, i) + row((j ? 'R' : 'L') + t(' 提交', ' sent'), point.sent ? point.candidate : null, i)).join('')}
    </tbody></table></div><p class="fine-print">${point.sent ? t('有提交', 'Committed') : t('未提交', 'No commit')} · ${t('决策耗时', 'Latency')} ${point.latency} ms
    ${point.events.length ? ' · ' + esc(point.events.join(', ')) : ''}</p>`;
}

export function replay(arg, ext) {
  if (arg === 'pair') return pairs(ext);
  const records = state.data.records;
  const r =
    records.find((x) => x.id === arg) ||
    records.find((x) => x.id === 'clarified-held-27b.25' && x.views.length) ||
    records.find((x) => x.views.length) ||
    records[0];
  if (!r) {
    screen.innerHTML = `<p class="empty">${t('暂无实验', 'No experiments')}</p>`;
    return;
  }
  if (arg && arg !== r.id)
    toast(t('未找到指定实验，已打开示例。', 'Experiment not found, opening an example.'));
  const batch = records.filter((x) => x.group === r.group);
  const idx = batch.indexOf(r);
  const count = r.frames;
  const cams = r.views;
  screen.innerHTML = `<div class="page-wrap">
    <div class="page-title"><div><h1>${t('实验回放', 'Experiment replay')}</h1>
      <p>${t('第六阶段 · 仿真记录 · 只读', 'Stage 6 · Simulation · Read only')} · ${esc(r.group)} · S${r.seed} / L${r.layout}</p></div>
      <div class="row replay-tools">
        <a class="button" id="pair-browse" href="#replay/pair/${state.data.audit.pairs.find((p) => [p.before, p.after].includes(r.id))?.layout ?? '0'}">${icon('columns')} ${t('同场对照', 'Matched pairs')}</a>
        <button id="choose">${icon('search')} ${t('全部实验', 'All episodes')} <small>${records.length}</small></button>
        <button id="previous" class="icon-only" title="${t('本批上一局', 'Previous episode')}" ${idx < 1 ? 'disabled' : ''}>${icon('back')}</button>
        <button id="following" class="icon-only" title="${t('本批下一局', 'Next episode')}" ${idx === batch.length - 1 ? 'disabled' : ''}>${icon('arrow')}</button>
        <button id="export" disabled>${icon('save')} ${t('导出轨迹', 'Export')}</button>
      </div></div>
    <div class="replay-grid">
      <section class="panel player">
        <header class="panel-head"><div><h2>${esc(taskName(r.task))}</h2><small>${esc(r.task)} · ${r.seen === '1' ? t('已见布局', 'Seen layout') : t('首次布局', 'New layout')}</small></div>
        <div class="seg">${cams.map((c, i) => `<button data-view="${i}" class="${i ? '' : 'on'}">${camName(c)}</button>`).join('')}</div></header>
        <div class="film-grid ${cams.length === 1 ? 'solo' : ''}">
          ${cams
            .map(
              (
                c,
                i,
              ) => `<button class="camera ${i ? 'mini' : 'feature'}" data-track="${i}" title="${camName(c)}">
            <video muted playsinline preload="auto" src="${video(r, c)}"></video><span class="cam-tag">${c}</span></button>`,
            )
            .join('')}
        </div>
        <p class="fine-print" id="no-codec" hidden></p>
        ${cams.length ? '' : `<p class="empty">${t('尚未准备这局视频，仍可按帧查动作和观测。下载完整视频请执行', 'No video cached. You can inspect logged frames. To fetch media run')} <code>python scripts/rua_board/prepare.py --videos</code></p>`}
        <div class="seek"><input aria-label="${t('定位帧', 'Frame')}" id="scrub" type="range" min="0" max="${count - 1}" value="0" step="1"><div id="ticks"></div></div>
        <div class="playback">
          <button class="icon-only" id="earlier" title="←">${icon('prev', 15)}</button>
          <button class="icon-only primary" id="play" title="Space">${icon('play')}</button>
          <button class="icon-only" id="later" title="→">${icon('next', 15)}</button>
          <span class="mono" id="frame"></span><span class="muted" id="seconds"></span>
          <select id="speed" aria-label="${t('播放速度', 'Playback speed')}">${[0.25, 0.5, 1, 1.5, 2].map((v) => `<option ${v === 1 ? 'selected' : ''} value="${v}">${v}×</option>`).join('')}</select>
          <button id="fullscreen" title="${t('全屏', 'Fullscreen')}" class="plain icon-only">${icon('full')}</button>
        </div>
        <div class="now-playing"><span class="badge blue" id="now-phase">…</span><span id="now-words"></span></div>
        <div class="intervention"><span id="admission"></span><button id="jump-update" hidden class="small">${icon('target', 14)} ${t('跳到改口前一帧', 'Before revision')}</button></div>
      </section>
      <aside class="audit panel">${details(r, records)}
        <div class="side-tabs"><button data-plot="phases" class="on">${t('执行时间线', 'Execution timeline')}</button>
          <button data-plot="actions">${t('双臂数据', 'Joint states')}</button></div>
        <div id="phases"><p class="loading">${t('正在解压原始记录…', 'Decoding logs…')}</p></div>
        <div id="actions" hidden><div id="joint-rows"></div><p class="fine-print"><span id="origin"></span> ${t('回执为仿真调用返回，缺失时不推算。实测值在本次提议之前取得，不代表动作后的到位误差。', 'Return means the simulation call returned. Values measured before the proposed command cannot establish its tracking error.')}</p></div>
      </aside>
    </div>
    <p class="source-line">${t('按连续采集序号对齐，序号从 0 开始。25 fps 为录像速度，不能推断控制频率。— 表示没有对应记录。', 'Zero-based acquisition sequence. Video plays at 25 fps, independent of control timing. A dash means missing data.')}</p>
  </div>`;
  const abort = new AbortController();
  const tiles = all('[data-track]'),
    media = all('.film-grid video');
  const master = media[0];
  let frame = 0,
    trace,
    currentPhase = -1,
    playing = false,
    timer,
    disposed = false,
    startMs,
    startFrame,
    movie = !!master;
  const rate = () => Number($('#speed').value);
  const cursor = $('#scrub');
  const action = () => ($('#joint-rows').innerHTML = joints(trace?.series[frame]));
  function render(f, force = false) {
    f = Math.max(0, Math.min(count - 1, f));
    if (frame === f && !force) return;
    frame = f;
    cursor.value = frame;
    $('#frame').textContent = frame + ' / ' + (count - 1);
    $('#seconds').textContent = (frame / FPS).toFixed(2) + ' s';
    $('#earlier').disabled = !frame;
    $('#later').disabled = frame >= count - 1;
    if (!trace) return;
    const p = trace.series[f];
    $('#admission').textContent = !p
      ? t('末帧观测', 'Final frame')
      : p.sent
        ? p.applied_ms != null
          ? t('已提交 · 仿真已返回', 'Committed · call returned')
          : t('已提交 · 无回执记录', 'Committed · return unrecorded')
        : p.candidate
          ? t('提议未提交', 'Proposal withheld')
          : t('本帧无提交', 'No command');
    const changes = trace.changes,
      j = changes.findLastIndex((c) => c.step <= f);
    if (j !== currentPhase || force) {
      currentPhase = j;
      const event = changes[j];
      $('#now-phase').textContent = event ? phase(event.phase) : '—';
      $('#now-words').textContent = event?.words || '—';
      const wrap = $('#phases');
      const selected = all('#phases button');
      selected.forEach((b, i) => b.classList.toggle('on', i === j));
      const target = selected[j];
      if (target && wrap.offsetHeight) {
        const y = target.getBoundingClientRect().top - wrap.getBoundingClientRect().top;
        if (y < 0 || y + target.offsetHeight > wrap.clientHeight) wrap.scrollTop += y - 30;
      }
    }
    if (!$('#actions').hidden) action();
  }
  function seek(f) {
    render(f, true);
    media.forEach((v) => {
      if (!v.error) v.currentTime = (frame + 0.2) / FPS;
    });
    startFrame = frame;
    startMs = performance.now();
  }
  function pause() {
    playing = false;
    cancelAnimationFrame(timer);
    media.forEach((v) => v.pause());
    if (!disposed) $('#play').innerHTML = icon('play');
  }
  function tick() {
    if (!playing || disposed) return;
    const f = movie
      ? Math.floor(master.currentTime * FPS + 1e-4)
      : startFrame + Math.floor(((performance.now() - startMs) * FPS * rate()) / 1000);
    if (movie)
      media.slice(1).forEach((v) => {
        if (!v.error && Math.abs(v.currentTime - master.currentTime) > 0.055)
          v.currentTime = master.currentTime;
      });
    render(f);
    if (f >= count - 1 || (movie && master.ended)) {
      pause();
      render(count - 1);
    } else timer = requestAnimationFrame(tick);
  }
  function toggle() {
    if (playing) {
      pause();
      return;
    }
    if (frame === count - 1) seek(0);
    playing = true;
    $('#play').innerHTML = icon('pause');
    startFrame = frame;
    startMs = performance.now();
    if (movie)
      media.forEach((v) => {
        if (!v.error)
          v.play().catch((e) => {
            if (!disposed && playing && v === master && e.name !== 'AbortError') {
              pause();
              issue(e);
            }
          });
      });
    tick();
  }
  media.forEach(
    (v) =>
      (v.onerror = () => {
        if (disposed) return;
        if (v === master) {
          pause();
          movie = false;
        }
        $('#no-codec').hidden = false;
        $('#no-codec').textContent = t(
          '当前浏览器未能播放 H.264，建议使用 Edge 或 Chrome。仍可查看数据。',
          'H.264 unavailable. Try Edge or Chrome. Logs are still accessible.',
        );
      }),
  );
  const select = (i) => {
    tiles.forEach((el, j) => {
      el.classList.toggle('feature', i === j);
      el.classList.toggle('mini', i !== j);
    });
    all('[data-view]').forEach((el, j) => el.classList.toggle('on', i === j));
  };
  tiles.forEach(
    (el, i) => (el.onclick = () => (el.classList.contains('feature') ? toggle() : select(i))),
  );
  all('[data-view]').forEach((el, i) => (el.onclick = () => select(i)));
  all('[data-plot]').forEach(
    (el, i) =>
      (el.onclick = () => {
        all('[data-plot]').forEach((b, j) => b.classList.toggle('on', i === j));
        $('#actions').hidden = i !== 1;
        $('#phases').hidden = i === 1;
        render(frame, true);
      }),
  );
  $('#earlier').onclick = () => {
    pause();
    seek(frame - 1);
  };
  $('#later').onclick = () => {
    pause();
    seek(frame + 1);
  };
  cursor.oninput = () => {
    pause();
    seek(+cursor.value);
  };
  $('#speed').onchange = () => {
    media.forEach((v) => (v.playbackRate = rate()));
    startFrame = frame;
    startMs = performance.now();
  };
  $('#play').onclick = toggle;
  $('#fullscreen').onclick = () =>
    document.fullscreenElement ? document.exitFullscreen() : $('.player').requestFullscreen();
  $('#previous').onclick = () => (location.hash = 'replay/' + batch[idx - 1].id);
  $('#following').onclick = () => (location.hash = 'replay/' + batch[idx + 1].id);
  $('#choose').onclick = () => {
    pause();
    browse(records, r);
  };
  function keys(e) {
    if (
      $('#modal').open ||
      e.ctrlKey ||
      e.altKey ||
      e.metaKey ||
      e.target.matches('input,select,textarea')
    )
      return;
    if (e.code === 'Space' && !e.target.matches('button,a')) {
      e.preventDefault();
      toggle();
    }
    if (['ArrowRight', 'ArrowLeft'].includes(e.key)) {
      e.preventDefault();
      pause();
      seek(frame + (e.key === 'ArrowLeft' ? -1 : 1));
    }
  }
  document.addEventListener('keydown', keys);
  render(0, true);
  api('/trace/' + r.id, undefined, abort.signal)
    .then((log) => {
      if (disposed) return;
      trace = log;
      $('#origin').textContent =
        log.time_origin === 'sent'
          ? t('时间从首帧发送算起。', 'Times since the first send.')
          : t('时间从首帧采集完成算起。', 'Times since the first observation.');
      const change = log.changes.find((c) => c.generation > 0);
      if (change) {
        $('#jump-update').hidden = false;
        $('#jump-update').onclick = () => {
          pause();
          seek(change.step - 1);
        };
      }
      $('#export').disabled = false;
      $('#export').onclick = () => download({ episode: r, ...log }, r.id);
      const revised = (c, i) => i > 0 && log.changes[i - 1].generation !== c.generation;
      $('#phases').innerHTML = log.changes
        .map(
          (c, i) => `<button data-step="${c.step}">
      <span class="mono">${String(c.step).padStart(3, '0')}</span><i></i><b>${esc(phase(c.phase))}</b>
      ${revised(c, i) ? `<span class="badge warn">${t('指令变更', 'Revision')}</span>` : ''}
      <small>${esc(c.phase)} · G${c.generation}</small></button>`,
        )
        .join('');
      $('#ticks').innerHTML = log.changes
        .map(
          (c, i) =>
            `<i class="${revised(c, i) ? 'revision' : ''}" style="left:${(100 * c.step) / (count - 1)}%"></i>`,
        )
        .join('');
      all('[data-step]').forEach(
        (b) =>
          (b.onclick = () => {
            pause();
            seek(+b.dataset.step);
          }),
      );
      render(frame, true);
    })
    .catch((e) => {
      if (!disposed) $('#phases').textContent = e.message;
    });
  return () => {
    disposed = true;
    pause();
    abort.abort();
    document.removeEventListener('keydown', keys);
    media.forEach((v) => {
      v.onerror = null;
      v.removeAttribute('src');
      v.load();
    });
  };
}
