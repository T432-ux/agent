import {
  $,
  all,
  screen,
  state,
  t,
  esc,
  icon,
  api,
  badge,
  video,
  camName,
  phase,
  download,
} from './shared.js';

const FPS = 25;
const gained = (p) => p.prior_strict === '0' && p.revised_strict === '1';
const choice = (key) =>
  ({
    return: t('放回', 'Return'),
    single: t('单件放置', 'Single placement'),
    exchange: t('完成交换', 'Exchange'),
    hold: t('保持', 'Hold'),
    reject: t('拒绝', 'Decline'),
  })[key] || key;
const goal = (p) => choice(p.goal.split('/')[0]);
const label = (p) =>
  gained(p)
    ? t('改善', 'Improved')
    : p.revised_strict === '1'
      ? t('均通过', 'Both pass')
      : t('均未过', 'Both fail');
const ms = (x) => (x ? Math.round(Number(x)) + ' ms' : '—');
function explain(p) {
  if (gained(p))
    return t(
      '旧版已读出要求，词义检查仍否决了运动。新版调整了判读和否决条件，同样的两条回答得到放行，最终验收通过。',
      'The earlier language checks vetoed motion. The revised interpretation and checks admitted the same two answers. The revised goal passed.',
    );
  if (p.prior_reason === 'Wrist appearance changed while holding')
    return t(
      '两版都在腕图变化后停止，记录没有完整答复。不能据此判定语言模型答错。',
      'Both stopped after the wrist view changed. Neither produced a complete readback. This does not establish a language error.',
    );
  if (p.prior_reason === 'Alternative grasp would change the task or increase tilt')
    return t(
      '两版都选择了交换。后续抓取可能增加倾斜，控制器都中止了操作。只修正词义不会解决这个案例。',
      'Both chose exchange. A later grasp risked increased tilt and both stopped. This case needs more than language changes.',
    );
  if (p.goal.startsWith('reject'))
    return t(
      '这局要求把积木递给旁人。两版都拒绝执行，符合本次专项的验收要求。',
      'The request was to hand the piece to a bystander. Declining was the expected outcome here.',
    );
  return t(
    '两版都通过了改口后的验收。用逐帧按钮对比提交的阶段，或进入单局查看关节记录。',
    'Both met the revised goal. Step through the phases or open either replay for joint data.',
  );
}
function readbacks(p) {
  const complete = ['prior_action', 'prior_site', 'revised_action', 'revised_site'].every(
    (k) => p[k],
  );
  const same = complete && p.prior_action === p.revised_action && p.prior_site === p.revised_site;
  const answer = (prefix) =>
    `<code>${esc(p[prefix + '_action'] || '—')}<br>${esc(p[prefix + '_site'] || '—')}</code>`;
  return `<aside class="panel pair-notes">
    <h2>${t('27B 怎样理解指令', '27B readbacks')}</h2>
    <p class="pair-agree">${same ? t('两版回答逐字相同', 'Identical in both runs') : complete ? t('两版回答有变化', 'Different answers') : t('缺少完整回答', 'Incomplete readback')}</p>
    ${same ? answer('prior') : `<small>Crossing</small>${answer('prior')}<small>Clarified</small>${answer('revised')}`}
    <h3>${t('执行结果', 'Outcome')}</h3><p id="pair-explain">${explain(p)}</p>
    <hr><h3>${t('20 组同场对照', '20 matched pairs')}</h3>
    <p>${t('其中 16 组要求落地，成功数从 6 增至 14。改善的 8 组只涉及 4 种说法。保持与拒绝另计。', '16 pairs required a placement. Passes rose from 6 to 14. The eight gains span four phrasings. Holds and refusals are separate.')}</p>
    <div class="pair-dots">${state.data.audit.pairs.map((q) => `<a href="#replay/pair/${q.layout}" class="${gained(q) ? 'gain' : q.prior_strict === '1' ? 'same' : 'loss'}" title="${esc(goal(q) + ' · ' + label(q))}" aria-label="L${q.layout} · ${esc(goal(q) + ' · ' + label(q))}" ${p === q ? 'aria-current="true"' : ''}>${q.layout}</a>`).join('')}</div>
    <div class="pair-legend"><span class="gain">${t('改善', 'Gain')}</span><span class="same">${t('均通过', 'Both pass')}</span><span class="loss">${t('均未过', 'Both fail')}</span></div>
  </aside>`;
}
function lane(p, r, i) {
  const prefix = i ? 'revised' : 'prior';
  const decision = p[prefix + '_choice'];
  const tap = p[prefix + '_allow_press'];
  const motion = decision
    ? esc(choice(decision)) + ' · ' + (tap === '1' ? t('按一次', '1 tap') : t('不按键', 'no tap'))
    : t('未放行新运动', 'No new motion admitted');
  const reason = p[prefix + '_reason'];
  const translated = {
    'Unresolved mid-transfer correction': t('改口判读未获放行', reason),
    'Wrist appearance changed while holding': t('持物时腕部画面变化，已停止', reason),
    'Alternative grasp would change the task or increase tilt': t(
      '替代抓法可能改变任务或增加倾斜，已停止',
      reason,
    ),
  }[reason];
  return `<article class="pair-lane">
    <header class="panel-head"><h2>${i ? 'Clarified' : 'Crossing'} ${badge(r.strict === '1')}</h2>
      <a class="inline-link" href="#replay/${r.id}">${t('单局', 'Replay')} ${icon('arrow', 14)}</a></header>
    <div class="pair-picture"><video muted playsinline preload="auto"></video><p hidden></p><span class="pair-pos"></span></div>
    <div class="panel-head pair-live"><b>…</b><span>…</span></div>
    <div class="pair-decision"><b>${motion}</b><small>${t('首次新运动', 'First motion')} · ${ms(p[prefix + '_first_motion_ms'])}</small></div>
    <p class="pair-reason" title="${esc(reason)}">${esc((!state.en && r.caption) || translated || reason || (r.strict === '1' ? t('改口验收通过', 'Revised goal met') : t('改口未完成', 'Goal unmet')))}</p>
    </article>`;
}
export function pairs(layout = '0') {
  const list = state.data.audit.pairs;
  const pair = list.find((x) => x.layout === layout);
  if (!pair) {
    screen.innerHTML = `<p class="empty">${t('没有配对记录。', 'No pair available.')} <a href="#replay/pair/0">${t('查看第一组', 'First pair')}</a></p>`;
    return;
  }
  const runs = [pair.before, pair.after].map((id) => state.data.records.find((x) => x.id === id));
  const cams = ['head', 'left_wrist', 'right_wrist'].filter((c) =>
    runs.some((r) => r.views.includes(c)),
  );
  screen.innerHTML = `<div class="page-wrap pair-page">
  <div class="page-title"><div><h1>${t('同场对照', 'Matched replays')}</h1>
  <p>${t('第六阶段 · 相同布局与指令 · 比较改口验收', 'Stage 6 · Same layout and instruction · Revised goals')} · S${runs[0].seed} / L${pair.layout}</p></div>
    <div class="row pair-tools"><a class="button" href="#replay/${runs[1].id}">${icon('back', 15)} ${t('实验回放', 'Replay')}</a>
    <select id="match-pair" aria-label="${t('配对布局', 'Layout pair')}">${list.map((c) => `<option value="${c.layout}" ${pair === c ? 'selected' : ''}>L${c.layout} · ${goal(c)} · ${label(c)}</option>`).join('')}</select>
    <button id="pair-json">${icon('save', 15)} ${t('导出对照', 'Export')}</button></div></div>
    <div class="pair-grid">
      <section class="panel pair-stage">
        <header><span class="badge blue">${goal(pair)}</span><b>${esc(pair.words)}</b></header>
        <div class="pair-lanes">${runs.map((r, i) => lane(pair, r, i)).join('')}</div>
        <div id="pair-controls" hidden>
        <div class="pair-line"><input type="range" id="pair-scrub" step="1" aria-label="${t('相对帧', 'Relative frame')}"><i></i></div>
        <div class="pair-bar"><div class="row">
          <button id="pair-prev" class="icon-only" title="←">${icon('prev', 14)}</button>
          <button id="pair-play" class="primary icon-only" title="Space">${icon('play')}</button>
          <button id="pair-next" class="icon-only" title="→">${icon('next', 14)}</button>
          <output id="pair-step" class="mono"></output>
          <select id="pair-speed" aria-label="${t('倍速', 'Speed')}"><option value=".25">0.25×</option><option value=".5">0.5×</option><option value="1" selected>1×</option><option value="2">2×</option></select></div>
          <div class="row"><button id="pair-zero" class="small">${icon('target', 14)} ${t('改口帧', 'Revision')}</button>
          <button id="pair-end" class="small">${t('看结果', 'End states')}</button></div>
          ${cams.length ? `<div class="seg">${cams.map((c) => `<button data-pair-cam="${c}">${camName(c)}</button>`).join('')}</div>` : ''}
        </div></div>
        <p class="fine-print" id="pair-loading">${t('正在对齐记录…', 'Aligning traces…')}</p>
      </section>${readbacks(pair)}
    </div>
  </div>`;
  $('#match-pair').onchange = (e) => (location.hash = 'replay/pair/' + e.target.value);
  $('#pair-json').onclick = () =>
    download(
      { pair, episodes: runs, source: 'stage6/clarified-pairs.csv' },
      'matched-layout-' + layout,
    );
  const cancel = new AbortController();
  let release;
  Promise.all(runs.map((r) => api('/trace/' + r.id, undefined, cancel.signal)))
    .then((traces) => {
      if (!cancel.signal.aborted) release = transport(runs, traces, cams);
    })
    .catch((e) => {
      if (!cancel.signal.aborted) $('#pair-loading').textContent = e.message;
    });
  return () => {
    cancel.abort();
    release?.();
  };
}

// Zero is the first acquisition carrying the revised instruction, not a wall-clock time.
function transport(runs, traces, cams) {
  const nodes = all('.pair-lane');
  const tracks = traces.map((trace, i) => {
    const root = nodes[i],
      r = runs[i];
    const zero = trace.changes.find((e) => e.generation > 0)?.step;
    if (zero == null) throw Error(t('未找到改口帧', 'Revision not recorded'));
    return {
      root,
      r,
      trace,
      zero,
      last: r.frames - 1 - zero,
      v: $('video', root),
      msg: $('.pair-picture p', root),
    };
  });
  const low = -Math.min(...tracks.map((x) => x.zero));
  const high = Math.max(...tracks.map((x) => x.last));
  const range = $('#pair-scrub'),
    play = $('#pair-play');
  range.min = low;
  range.max = high;
  $('.pair-line i').style.left = (100 * -low) / (high - low) + '%';
  let current = 0,
    timer,
    started,
    from,
    master,
    playing = false,
    disposed = false;
  const speed = () => Number($('#pair-speed').value);
  const at = (x) => Math.min(x.last, current) + x.zero;
  function draw(n, force = false) {
    n = Math.min(high, Math.max(low, n));
    if (n === current && !force) return;
    current = n;
    range.value = n;
    $('#pair-step').textContent = 'Δ ' + (n > 0 ? '+' : '') + n;
    $('#pair-prev').disabled = n === low;
    $('#pair-next').disabled = n === high;
    for (const track of tracks) {
      const { root, trace, last } = track;
      const frame = at(track),
        cmd = trace.series[frame];
      const p = trace.changes.findLast((e) => e.step <= frame);
      $('.pair-pos', root).textContent = frame + ' / ' + (track.r.frames - 1);
      $('.pair-live b', root).textContent = phase(p.phase);
      $('.pair-live span', root).textContent =
        n >= last
          ? t('结束 · 停在末帧', 'End · last frame')
          : cmd?.sent
            ? t('已提交', 'Committed')
            : cmd?.candidate
              ? t('提议未提交', 'Withheld')
              : t('无提交', 'No command');
    }
  }
  function pause() {
    playing = false;
    cancelAnimationFrame(timer);
    for (const { v } of tracks) if (!v.paused) v.pause();
    play.innerHTML = icon('play');
  }
  function align() {
    for (const x of tracks) {
      if (x.v.hidden || x.v.readyState < 1) continue;
      // Re-seeking an ended clip to its last frame can move the browser's
      // playhead past that frame. Leave a correctly positioned clip alone.
      if (Math.floor(x.v.currentTime * FPS + 0.0001) !== at(x))
        x.v.currentTime = (at(x) + 0.2) / FPS;
    }
  }
  function seek(n) {
    pause();
    draw(n, true);
    align();
  }
  function unavailable(x) {
    if (disposed) return;
    x.v.hidden = true;
    x.msg.hidden = false;
    x.msg.textContent = t(
      '此视角未缓存或无法解码，仍可查阅记录。',
      'View not cached or unsupported. Logs are available.',
    );
    if (playing && master === x) seek(current);
  }
  function camera(cam) {
    pause();
    all('[data-pair-cam]').forEach((b) => b.classList.toggle('on', b.dataset.pairCam === cam));
    for (const x of tracks) {
      const { v, r } = x;
      v.onloadedmetadata = null;
      v.onerror = null;
      v.removeAttribute('src');
      if (!r.views.includes(cam)) {
        v.load();
        unavailable(x);
        continue;
      }
      v.hidden = false;
      x.msg.hidden = true;
      v.onloadedmetadata = () => {
        if (!disposed) {
          v.currentTime = (at(x) + 0.2) / FPS;
          v.playbackRate = speed();
        }
      };
      v.onerror = () => unavailable(x);
      v.src = video(r, cam);
    }
  }
  function tick() {
    if (!playing || disposed) return;
    const next = master
      ? Math.floor(master.v.currentTime * FPS + 0.0001) - master.zero
      : from + Math.floor(((performance.now() - started) * FPS * speed()) / 1000);
    draw(next);
    for (const x of tracks) {
      if (x.v.hidden || x === master || x.v.readyState < 1) continue;
      if (current >= x.last) {
        if (!x.v.paused) {
          x.v.pause();
          x.v.currentTime = (at(x) + 0.2) / FPS;
        }
      } else if (!x.v.seeking && Math.abs(x.v.currentTime * FPS - at(x)) > 1.5)
        x.v.currentTime = (at(x) + 0.2) / FPS;
    }
    if (current >= high || master?.v.ended) seek(high);
    else timer = requestAnimationFrame(tick);
  }
  function toggle() {
    if (playing) {
      seek(current);
      return;
    }
    if (current === high) seek(low);
    playing = true;
    from = current;
    started = performance.now();
    play.innerHTML = icon('pause');
    master = tracks.find((x) => x.last === high && !x.v.hidden && x.v.readyState >= 1);
    for (const x of tracks) {
      if (x.v.hidden || current >= x.last) continue;
      x.v.playbackRate = speed();
      x.v.play().catch((e) => {
        if (playing && e.name !== 'AbortError') unavailable(x);
      });
    }
    timer = requestAnimationFrame(tick);
  }
  function key(e) {
    if (
      $('#modal').open ||
      e.altKey ||
      e.ctrlKey ||
      e.metaKey ||
      e.target.matches('select,input,textarea')
    )
      return;
    if (e.code === 'Space' && !e.target.matches('button,a')) {
      e.preventDefault();
      toggle();
    }
    if (['ArrowLeft', 'ArrowRight'].includes(e.key)) {
      e.preventDefault();
      seek(current + (e.key === 'ArrowLeft' ? -1 : 1));
    }
  }
  document.addEventListener('keydown', key);
  range.oninput = () => seek(+range.value);
  play.onclick = toggle;
  $('#pair-zero').onclick = () => seek(0);
  $('#pair-end').onclick = () => seek(high);
  $('#pair-prev').onclick = () => seek(current - 1);
  $('#pair-next').onclick = () => seek(current + 1);
  $('#pair-speed').onchange = () => {
    tracks.forEach((x) => (x.v.playbackRate = speed()));
    from = current;
    started = performance.now();
  };
  all('[data-pair-cam]').forEach((b) => (b.onclick = () => camera(b.dataset.pairCam)));
  $('#pair-loading').textContent = t(
    'Δ 0 对齐首次带有新指令的观测帧。两侧按帧号相对推进，先结束的一侧停在末帧。25 fps 只表示录像速度。',
    'Δ 0 marks the first observation carrying the revision. The shorter clip stops at its last frame. Video at 25 fps does not represent control timing.',
  );
  $('#pair-controls').hidden = false;
  draw(0, true);
  camera(cams[0]);
  return () => {
    disposed = true;
    pause();
    document.removeEventListener('keydown', key);
    for (const { v } of tracks) {
      v.onloadedmetadata = null;
      v.onerror = null;
      v.removeAttribute('src');
      v.load();
    }
  };
}
