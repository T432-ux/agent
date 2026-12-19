export const $ = (q, root = document) => root.querySelector(q);
export const all = (q, root = document) => Array.from(root.querySelectorAll(q));
export const screen = $('#screen');
export const state = { en: localStorage.getItem('board_lang') === 'en', data: null, native: null };
export const t = (cn, en) => (state.en ? en : cn);
export const esc = (v) =>
  String(v ?? '').replace(
    /[&<>"']/g,
    (k) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[k],
  );
const paths = {
  home: 'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
  code: 'M7 7l-5 5 5 5m10-10 5 5-5 5m-3-14-4 18',
  terminal: 'M3 4h18v16H3zM7 9l3 3-3 3m6 0h4',
  play: 'M6 4l14 8-14 8z',
  pause: 'M7 5v14m10-14v14',
  stop: 'M5 5h14v14H5z',
  next: 'M5 5l11 7-11 7zm14 0v14',
  prev: 'M19 5L8 12l11 7zM5 5v14',
  video: 'M3 5h12v14H3zM15 10l6-4v12l-6-4z',
  film: 'M3 5h18v14H3zM10 9l5 3-5 3z',
  chart: 'M3 3v18h18M8 16v-5m5 5V6m5 10V9',
  book: 'M12 6Q6 2 2 5v14q4-3 10 1 5-4 10-1V5q-4-3-10 1v14',
  prompt: 'M5 3h14v18H5zM9 8h6m-6 4h6m-6 4h4',
  chevron: 'M9 6l6 6-6 6',
  back: 'M20 12H4m7-7-7 7 7 7',
  arrow: 'M4 12h16m-7-7 7 7-7 7',
  down: 'M6 9l6 6 6-6',
  up: 'M6 15l6-6 6 6',
  close: 'M6 6l12 12M18 6 6 18',
  plus: 'M12 5v14M5 12h14',
  minus: 'M5 12h14',
  check: 'M4 12l5 5L20 6',
  columns: 'M3 4h18v16H3zM12 4v16',
  search: 'M16 16l5 5M10.5 18a7.5 7.5 0 1 0 0-15 7.5 7.5 0 1 0 0 15',
  box: 'M12 2 3 7v10l9 5 9-5V7zm0 20V12l9-5M3 7l9 5M8 4.5l9 5',
  clock: 'M12 7v5l3 2M12 22a10 10 0 1 0 0-20 10 10 0 1 0 0 20',
  refresh: 'M20 11a8 8 0 1 0-2 6m2-12v6h-6',
  full: 'M4 9V4h5m6 0h5v5m0 6v5h-5m-6 0H4v-5',
  image: 'M3 4h18v16H3zM3 17l6-6 5 5 3-3 4 4M15 9h1',
  zoom: 'M16 16l5 5M10.5 18a7.5 7.5 0 1 0 0-15 7.5 7.5 0 1 0 0 15M7 10.5h7m-3.5-3.5v7',
  camera: 'M3 7h4l2-3h6l2 3h4v13H3zM12 17a4 4 0 1 0 0-8 4 4 0 1 0 0 8',
  copy: 'M9 9h12v12H9zM5 15H3V3h12v2',
  link: 'M14 3h7v7m0-7L10 14m0-9H4v15h15v-6',
  dot: 'M12 21a9 9 0 1 0 0-18 9 9 0 1 0 0 18M12 8v5m0 3v.2',
  info: 'M12 21a9 9 0 1 0 0-18 9 9 0 1 0 0 18M12 11v5m0-9v.2',
  layers: 'M3 7l9-5 9 5-9 5zM3 12l9 5 9-5M3 17l9 5 9-5',
  hand: 'M3 12V6l6-4m12 10V6l-6-4M5 14l4-6 3 2 3-2 4 6v6H5z',
  target: 'M2 12h5m10 0h5M12 2v5m0 10v5M12 20a8 8 0 1 0 0-16 8 8 0 1 0 0 16M12 12h.1',
  save: 'M12 3v12m-5-5 5 5 5-5M4 16v5h16v-5',
  keyboard: 'M2 5h20v14H2zM6 9h.1m4 0h.1m4 0h.1m4 0h.1M6 12h.1m4 0h.1m4 0h.1m4 0h.1M8 15h8',
  settings: 'M4 6h4m4 0h8M4 12h10m4 0h2M4 18h4m4 0h8M8 4v4m8 2v4m-6 2v4',
};
export function icon(k, size = 17) {
  return `<svg class="icon" width="${size}" height="${size}" viewBox="0 0 24 24" aria-hidden="true" fill="${['play', 'stop', 'next', 'prev'].includes(k) ? 'currentColor' : 'none'}" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="${k === 'pause' ? 4 : 1.8}"><path d="${paths[k] || paths.box}"/></svg>`;
}
export async function api(path, body, signal) {
  const r = await fetch(
    path,
    body === undefined
      ? { signal }
      : {
          method: 'POST',
          body: JSON.stringify(body),
          headers: { 'Content-Type': 'application/json' },
          signal,
        },
  );
  const value = await r.json();
  if (!r.ok || value?.ok === false) throw Error(value.error || 'HTTP ' + r.status);
  return value;
}
let hide;
export function toast(s) {
  const el = $('#toast');
  el.textContent = s;
  el.hidden = false;
  clearTimeout(hide);
  hide = setTimeout(() => (el.hidden = true), 4100);
}
export function issue(e) {
  if (e?.name !== 'AbortError') toast(e.message || String(e));
}
export function modal(title, html, compact = false) {
  const dialog = $('#modal');
  dialog.className = compact ? 'compact' : '';
  $('#dialogue').innerHTML =
    `<div class="panel-head"><h2>${esc(title)}</h2><button id="close" class="plain icon-only" aria-label="${t('关闭', 'Close')}">${icon('close', 20)}</button></div>
      <div class="dialog-body">${html}</div>`;
  $('#close').onclick = () => dialog.close();
  if (!dialog.open) dialog.showModal();
  return dialog;
}
export function download(data, name) {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(
    new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }),
  );
  a.download = name + '.json';
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 2500);
}
export const groupName = (g) =>
  state.en
    ? g
    : {
        Generalization: '泛化',
        Memory: '记忆',
        Precision: '精度',
        'Long-Horizon': '长程',
        Open: '开放指令',
        Practice: '本地练习',
      }[g] || g;
export const taskName = (n) =>
  state.en
    ? n.replaceAll('_', ' ')
    : (state.data.snapshot.tasks[n.replace(/_random$/, '')]?.title || n) +
      (n.endsWith('_random') ? ' · 随机' : '');
export const phase = (p) =>
  state.en
    ? p
    : {
        ready: '就绪',
        closed: '已关闭',
        over: '已结束',
        failed: '失败',
        starting: '启动中',
        queued: '排队中',
        running: '运行中',
        halted: '已停止',
        thinking: '推理中',
        stop: '停止',
        stopped: '已关闭',
        stopping: '正在关闭',
        park: '移开双臂',
        approach: '接近',
        lower: '下降',
        close: '合爪',
        lift: '抬升',
        carry: '搬运',
        hover: '保持',
        reverse: '折返',
        deposit: '落位',
        release: '松爪',
        withdraw: '撤手',
        clear: '让出视野',
        return: '回位',
        press: '按键',
        seek: '重定位',
        home: '回位',
        manual: '点动',
        wait: '等待',
        goto: '移动',
        gripper: '夹爪',
        descend: '下探',
        verified: '已核验',
      }[p] || p;
export const kind = (k) =>
  state.en
    ? k
    : {
        native: '原生任务',
        held_return: '持物放回',
        held_single: '单件放置',
        held_exchange: '完成交换',
        held_hold: '保持夹持',
        held_reject: '应拒绝',
        cancel: '取消',
        request: '接触前改口',
        replacement: '变更要求',
        reject: '应拒绝',
        recovery: '故障恢复',
        calibration: '校验',
        two_moves: '两次搬放',
      }[k] || k;
export const video = (r, c = 'head') => `/media/${r.id}/${c}.mp4`;
export const mediaLink = (r) => (r.views.length ? `#replay/${r.id}` : '#replay');
export const camName = (c) =>
  ({
    overhead: t('俯视', 'Overhead'),
    front: t('正面', 'Front'),
    wrist: t('腕部', 'Wrist'),
    head: t('头部', 'Head'),
    left_wrist: t('左腕', 'Left wrist'),
    right_wrist: t('右腕', 'Right wrist'),
  })[c] || c;
export function prettyDetail(s) {
  return esc(s)
    .split('\n')
    .map((line) =>
      line.startsWith('## ')
        ? `<h3>${line.slice(3)}</h3>`
        : line.startsWith('- ')
          ? `<div class="rule">${line.slice(2)}</div>`
          : line
            ? `<p>${line}</p>`
            : '',
    )
    .join('');
}
export const badge = (ok, yes = t('通过', 'Pass'), no = t('未通过', 'Failed')) =>
  `<span class="badge ${ok ? 'good' : 'bad'}">${ok ? yes : no}</span>`;
export async function copy(value) {
  try {
    await navigator.clipboard.writeText(value);
    toast(t('已复制', 'Copied'));
  } catch {
    modal(t('请选中后复制', 'Copy the text below'), `<pre>${esc(value)}</pre>`);
  }
}
export function frameLink(r) {
  const name = esc(r.caption || r.words || r.group);
  return `<a class="clip" href="${mediaLink(r)}"><div><video src="${video(r, r.views[0])}#t=0.04" aria-hidden="true" muted playsinline preload="metadata"></video><i>${icon('play', 13)}</i></div><span><b>${name}</b><small>${esc(kind(r.kind))} · ${t('布局', 'Layout')} ${r.layout}</small></span>${badge(r.strict === '1')}</a>`;
}
