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
  download,
} from './shared.js';

const cams = ['overhead', 'front', 'wrist'];
const engines = new Map();
const title = (spec) => (state.en ? spec.pick + ' → ' + spec.tray : spec.title);
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const called = (id, op, body) => api(`/work/${id}/${op}`, body);
const stamp = (id) => 'rua-editor-' + id;

class Engine {
  constructor(id) {
    this.id = id;
    this.jobs = 0;
    this.rev = 0;
    this.start();
  }
  start() {
    this.rev++;
    this.worker?.terminate();
    this.ready = false;
    this.error = '';
    this.token = null;
    if (!state.data.runtime) {
      this.error = t(
        '请先准备 Python 运行环境，手动操作仍可用。',
        'Run prepare.py to enable Python. Manual control is available.',
      );
      return;
    }
    const worker = new Worker('/ui/kernel.js', { type: 'module' });
    this.worker = worker;
    worker.onmessage = async ({ data }) => {
      if (this.worker !== worker) return;
      if (data.ready) {
        this.ready = true;
        return;
      }
      if (data.failed) {
        this.fail(data.failed);
        return;
      }
      if (data.token !== this.token) return;
      clearTimeout(this.timeout);
      try {
        await called(this.id, 'complete', data);
      } catch (e) {
        issue(e);
      } finally {
        this.token = null;
      }
    };
    worker.onerror = (e) => this.fail(e.message || 'Python worker failed');
    worker.onmessageerror = () => this.fail('Invalid worker message');
  }
  fail(message) {
    this.error = message;
    this.ready = false;
    if (this.token) {
      called(this.id, 'complete', { token: this.token, error: message }).catch(issue);
      this.token = null;
    }
  }
  async run(source) {
    if (!source.trim() || this.token || this.starting) return;
    this.starting = true;
    const rev = this.rev;
    try {
      const response = await called(this.id, 'begin', { code: source });
      if (rev !== this.rev) {
        await called(this.id, 'complete', { token: response.token, error: 'Cancelled' }).catch(
          () => {},
        );
        return;
      }
      this.token = response.token;
      this.jobs++;
      const job = this.jobs;
      this.worker.postMessage({ code: source, id: this.id, token: this.token });
      clearTimeout(this.timeout);
      this.timeout = setTimeout(() => {
        if (job === this.jobs && this.token) this.stop().catch(issue);
      }, 90000);
    } finally {
      this.starting = false;
    }
  }
  async stop() {
    this.rev++;
    clearTimeout(this.timeout);
    this.worker?.terminate();
    this.token = null;
    try {
      await called(this.id, 'halt', {});
    } finally {
      this.start();
    }
  }
  dispose() {
    this.rev++;
    clearTimeout(this.timeout);
    this.worker?.terminate();
    engines.delete(this.id);
  }
}
function engine(id) {
  if (!engines.has(id)) engines.set(id, new Engine(id));
  return engines.get(id);
}

async function pickSession(ids, index, initial) {
  const entries = await api('/work/list');
  const available = entries.filter(
    (r) => !ids.includes(r.id) && !['closed', 'failed', 'over'].includes(r.phase),
  );
  const dlg = modal(
    t('选择对局', 'Choose an episode'),
    `<div class="session-picker">
    <h3>${t('新建本地练习', 'New practice')}</h3>
    <label>${t('目标', 'Goal')} <select id="pick-task">${Object.entries(state.data.tasks)
      .map(
        ([n, s]) =>
          `<option value="${n}" ${n === initial?.task ? 'selected' : ''}>${title(s)}</option>`,
      )
      .join('')}</select></label>
    <label>${t('种子', 'Seed')} <select id="pick-seed">${[0, 1, 2].map((s) => `<option ${s === initial?.seed ? 'selected' : ''}>${s}</option>`).join('')}</select></label>
    <label>${t('布局', 'Layout')} <input id="pick-layout" type="number" value="${((initial?.layout ?? -1) + 1) % 50}" min="0" max="49"></label>
    <button id="new-table" class="primary">${icon('play')} ${t('开始任务', 'Start episode')}</button>
    ${available.length ? `<h3>${t('继续已有练习', 'Resume')}</h3>` : ''}
    ${available.map((r) => `<button data-existing="${r.id}">${title(state.data.tasks[r.task])} · S${r.seed} / L${r.layout} · ${phase(r.phase)}</button>`).join('')}
  </div>`,
    true,
  );
  const open = (id) => {
    const next = ids.slice();
    next[index] = id;
    dlg.close();
    location.hash = 'work/' + next.join(',');
  };
  all('[data-existing]', dlg).forEach((el) => (el.onclick = () => open(el.dataset.existing)));
  $('#new-table').onclick = async (e) => {
    const b = e.currentTarget;
    b.disabled = true;
    try {
      const r = await api('/work/start', {
        task: $('#pick-task').value,
        seed: +$('#pick-seed').value,
        layout: +$('#pick-layout').value,
      });
      open(r.ids[0]);
    } catch (err) {
      b.disabled = false;
      b.textContent = err.message;
    }
  };
}

function column(i, id, dual) {
  return `<section class="panel workstation" data-id="${id}">
    <header class="station-top">
      ${dual ? `<strong class="badge blue">${i ? t('右', 'R') : t('左', 'L')}</strong>` : ''}
      <div class="session-title"><b>MuJoCo</b><small></small></div>
      <span class="meter mono">—</span><span class="phase badge">…</span>
      <button class="finish small">${t('结束判分', 'Finish')}</button>
      <button class="swap small">${icon('refresh', 14)} ${t('换一局', 'Change')}</button>
    </header>
    <div class="station-content">
      <div class="sensors">
        <div class="cam-bar"><div class="seg cams">${cams.map((c, j) => `<button data-cam="${c}" class="${j === 0 ? 'on' : ''}">${camName(c)}</button>`).join('')}</div>
          <span class="xy mono"></span>
          <button class="plain icon-only zoom" title="${t('放大选点', 'Enlarge')}">${icon('zoom', 18)}</button>
        </div>
        <div class="photogrid">
          <div class="camera main-cam"><div class="loading">${t('正在启动仿真…', 'Starting physics…')}</div>
            <img alt="${t('主相机', 'Main camera')}" draggable="false" hidden>
            <span class="cam-tag">overhead</span><i class="crosshair" hidden></i>
          </div>
          <div class="small-cams">${[1, 2].map((j) => `<button class="camera mini" data-mini="${j}"><img alt="${camName(cams[j])}" hidden><span class="cam-tag">${cams[j]}</span></button>`).join('')}</div>
        </div>
        <div class="tele"><span>XYZ <b class="position mono">—</b> mm</span><span>${t('开度', 'Gap')} <b class="gap mono">—</b> mm</span></div>
        <div class="angle mono"></div>
        <div class="viewnote">${icon('target')} ${t('点击画面将原图坐标填入代码，不触发动作。', 'Click to insert original pixels into the editor. No motion.')}</div>
      </div>
      <div class="commands">
        <div class="goal"><b class="badge blue">${t('目标', 'Goal')}</b><strong>…</strong></div>
        <div class="mode-row"><div class="seg">${[
          ['python', 'code', t('写代码', 'Code')],
          ['manual', 'settings', t('手动', 'Manual')],
          ['agent', 'prompt', t('指令', 'Text')],
        ]
          .map(([k, g, w]) => `<button data-mode="${k}">${icon(g, 15)} ${w}</button>`)
          .join('')}</div>
        <button class="danger halt small">${icon('stop', 14)} ${t('停止', 'Stop')} <kbd>Esc</kbd></button></div>
        <section class="mode-pane" data-pane="python">
          <div class="snippets"></div>
          <div class="editor"><div class="line-numbers">1</div><textarea spellcheck="false" autocomplete="off" autocapitalize="off" wrap="off" aria-label="Python ${i + 1}"></textarea></div>
          <div class="console-row"><span class="kernel muted"></span><button class="clear small">${t('清空', 'Clear')}</button>
          <button class="primary run">${icon('play', 14)} ${t('运行', 'Run')} <kbd>Ctrl ↵</kbd></button></div>
        </section>
        <section class="mode-pane manual" data-pane="manual" hidden>
          <div class="row"><span class="stride"></span><label><input type="checkbox" class="fine"> ${t('微调', 'Fine')}</label></div>
          <div class="arrows">${['x', 'y', 'z', 'roll', 'pitch', 'yaw'].map((name) => `<div><button data-key="${name}-">−</button><b>${name}</b><button data-key="${name}+">+</button></div>`).join('')}</div>
          <div class="grip"><button data-key="open">${t('张开夹爪', 'Open')}</button><button data-key="close">${t('闭合夹爪', 'Close')}</button></div>
        </section>
        <section class="mode-pane language" data-pane="agent" hidden>
          <h3>${t('模型指令与途中改口', 'Model instructions and revisions')}</h3>
          <p class="model-note"></p>
          <textarea class="words" rows="3" maxlength="320" placeholder="${t('把橙色方块放进紫色托盘', 'Place the orange block in the purple tray')}"></textarea>
          <button class="primary send">${t('发送指令', 'Send instruction')}</button><div class="messages"></div>
        </section>
        <div class="results-bar"><b>${t('执行记录', 'Cell history')} <small class="cell-count">0</small></b><button class="plain small export">${icon('save', 14)} ${t('导出', 'Export')}</button></div>
        <div class="history"></div>
      </div>
    </div>
  </section>`;
}

class Pane {
  constructor(el, ids, index) {
    this.el = el;
    this.ids = ids;
    this.index = index;
    this.id = ids[index];
    this.q = (q) => $(q, el);
    this.cam = 'overhead';
    this.lastSeq = -1;
    this.engine = engine(this.id);
    this.area = this.q('.editor textarea');
    this.lastCount = -1;
    this.init();
    this.update();
  }
  init() {
    const q = this.q,
      area = this.area;
    q('.swap').onclick = () => pickSession(this.ids, this.index, this.data);
    q('.halt').onclick = () => this.stop();
    q('.finish').onclick = async () => {
      if (this.data?.verdict) return this.verdict();
      await called(this.id, 'finish', {});
    };
    const fine = q('.fine');
    fine.onchange = () => (q('.stride').textContent = fine.checked ? '5 mm / 1°' : '15 mm / 5°');
    fine.onchange();
    all('[data-key]', this.el).forEach(
      (b) =>
        (b.onclick = async () => {
          if (this.manual) return;
          this.manual = true;
          try {
            await called(this.id, 'manual', { key: b.dataset.key, fine: fine.checked });
          } finally {
            this.manual = false;
          }
        }),
    );
    all('[data-mode]', this.el).forEach((b) => (b.onclick = () => this.switchMode(b.dataset.mode)));
    this.switchMode(state.data.runtime ? 'python' : 'manual');
    q('.send').onclick = async () => {
      const field = q('.words');
      if (!field.value.trim()) return;
      await called(this.id, 'text', { words: field.value.trim() });
      if (this.engine.token) this.engine.start();
      field.value = '';
    };
    q('.model-note').innerHTML = state.data.model
      ? t(
          '只在本机仿真中执行。更改目标会撤回旧计划，练习仍按开局目标判分。',
          'Simulation only. Changes supersede the old plan. Practice grading keeps the original goal.',
        )
      : t(
          '当前未加载视觉模型。指定已验证的本地模型后，可在执行中发送新文字。下方入口可查看已归档的持物改口。',
          'No local model loaded. Supply a verified model for live changes. Archived examples remain available.',
        ) +
        `<pre>python scripts/rua_board/serve.py --model 27b</pre><a href="#replay/clarified-held-27b.25">${t('回放一次真实记录的改口', 'Replay a recorded revision')} →</a>`;
    q('.words').hidden = q('.send').hidden = !state.data.model;
    q('.run').onclick = () => this.run();
    q('.clear').onclick = () => {
      area.value = '';
      area.oninput();
      area.focus();
    };
    area.oninput = () => {
      sessionStorage.setItem(stamp(this.id), area.value);
      q('.line-numbers').textContent = area.value
        .split('\n')
        .map((_, i) => i + 1)
        .join('\n');
    };
    area.onscroll = () => (q('.line-numbers').scrollTop = area.scrollTop);
    area.onkeydown = (e) => {
      if (e.isComposing) return;
      if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
        e.preventDefault();
        this.run();
      }
      if (e.key === 'Tab' && !e.shiftKey) {
        e.preventDefault();
        this.insert('    ');
      }
    };
    const image = q('.main-cam img');
    all('[data-cam]', this.el).forEach((b) => (b.onclick = () => this.changeCam(b.dataset.cam)));
    all('[data-mini]', this.el).forEach(
      (b) => (b.onclick = () => this.changeCam(b.dataset.camName)),
    );
    image.onmousemove = (e) => {
      q('.xy').textContent = this.pixel(e, image).join(', ');
    };
    image.onclick = (e) => this.pick(e, image);
    q('.zoom').onclick = () => {
      if (!image.naturalWidth) return;
      const dlg = modal(
        camName(this.cam) + ' · ' + image.naturalWidth + ' × ' + image.naturalHeight,
        `<img id="enlarge" alt="${this.cam}" src="${image.src}"><p class="muted">${t('点选坐标并返回编辑器', 'Click a pixel to insert and return')}</p>`,
      );
      dlg.classList.add('wide');
      const zoom = $('#enlarge');
      zoom.onclick = (e) => {
        this.pick(e, zoom);
        dlg.close();
        this.area.focus();
      };
    };
    q('.export').onclick = async () => download(await called(this.id, 'export'), 'rua-' + this.id);
  }
  pixel(e, image) {
    const rect = image.getBoundingClientRect();
    return [e.clientX - rect.left, e.clientY - rect.top].map((n, i) => {
      const width = i ? image.naturalHeight : image.naturalWidth;
      return Math.min(
        width - 1,
        Math.max(0, Math.floor((n * width) / (i ? rect.height : rect.width))),
      );
    });
  }
  pick(e, image) {
    const [u, v] = this.pixel(e, image);
    const cross = this.q('.crosshair');
    cross.hidden = false;
    cross.style.left = ((u + 0.5) / image.naturalWidth) * 100 + '%';
    cross.style.top = ((v + 0.5) / image.naturalHeight) * 100 + '%';
    this.lastPoint = [u, v];
    this.snippets();
    this.switchMode('python');
    this.insert(`'${this.cam}', (${u}, ${v})`);
    this.q('.xy').textContent = u + ', ' + v;
  }
  insert(value, selection) {
    const a = this.area,
      pos = a.selectionStart,
      line = selection && pos && a.value[pos - 1] !== '\n' ? '\n' : '';
    a.setRangeText(line + value, pos, a.selectionEnd, 'end');
    if (selection && value.includes(selection)) {
      const start = pos + line.length + value.indexOf(selection);
      a.setSelectionRange(start, start + selection.length);
    }
    a.oninput();
    a.focus();
  }
  snippets() {
    if (!this.data) return;
    const cam = this.cam,
      spec = state.data.tasks[this.data.task];
    const [u, v] = this.lastPoint || [240, 180];
    const xy = `'${cam}', (${u}, ${v})`;
    const crop = [
      Math.max(0, u - 70),
      Math.max(0, v - 60),
      Math.min(480, u + 70),
      Math.min(360, v + 60),
    ];
    const actions = [
      ['look', `robot.look('${cam}', grid=True)`],
      ['look zoom', `robot.look('${cam}', crop=(${crop.join(', ')}), zoom=3)`],
      ['to_world', `p = robot.to_world(${xy})\nprint(p.xyz)`, xy],
      ['to_pixel', `print(robot.to_pixel(p.xyz, '${cam}'))`, 'p.xyz'],
      ['goto', 'print(robot.goto((0.0, -0.08, 0.16), dry_run=True))', 'dry_run=True'],
      ['goto by', 'print(robot.goto(by=(0, 0, 0.02)))', '(0, 0, 0.02)'],
      ['gripper', "print(robot.gripper('open'))", "'open'"],
      ['home', 'robot.home()'],
      ['wait', 'robot.wait(10)', '10'],
      ['state', 'print(robot.state())'],
      ['regions', 'print(robot.regions())'],
      ['image', `im = robot.image('${cam}')\nprint(im.shape)`],
      ['camera', `print(robot.camera('${cam}'))`],
      ['task', 'print(robot.task)'],
      ['place', `print(robot.place('${spec.pick}', '${spec.tray}'))`],
    ];
    this.q('.snippets').innerHTML = actions
      .map(([name, s]) => `<button title="${esc(s)}">${name}</button>`)
      .join('');
    all('.snippets button', this.el).forEach(
      (b, i) =>
        (b.onclick = () => {
          const [, s, sel] = actions[i];
          if (this.area.value && !sel)
            this.area.setSelectionRange(this.area.value.length, this.area.value.length);
          if (!sel && this.area.value && !this.area.value.endsWith('\n')) this.insert('\n');
          this.insert(s, sel);
        }),
    );
  }
  changeCam(c) {
    if (!cams.includes(c)) return;
    this.cam = c;
    this.lastPoint = null;
    this.q('.crosshair').hidden = true;
    this.q('.xy').textContent = '';
    all('[data-cam]', this.el).forEach((b) => b.classList.toggle('on', b.dataset.cam === c));
    this.frames(true);
    this.snippets();
  }
  frames(force = false) {
    if (this.data?.seq === undefined || (!force && this.data.seq === this.lastSeq)) return;
    this.lastSeq = this.data.seq;
    const order = [this.cam, ...cams.filter((c) => c !== this.cam)];
    all('.camera', this.el).forEach((shell, i) => {
      const img = $('img', shell),
        cam = order[i];
      shell.dataset.camName = cam;
      $('.cam-tag', shell).textContent = cam;
      img.onload = () => {
        img.hidden = false;
        this.q('.loading').hidden = true;
      };
      img.src = `/work/${this.id}/frame/${cam}.jpg?s=${this.lastSeq}`;
    });
  }
  switchMode(mode) {
    all('[data-mode]', this.el).forEach((b) => b.classList.toggle('on', b.dataset.mode === mode));
    all('[data-pane]', this.el).forEach((p) => (p.hidden = p.dataset.pane !== mode));
  }
  async run() {
    if (this.q('.run').disabled || !this.engine.ready) return;
    const code = this.area.value;
    if (!code.trim()) return toast(t('先填入 Python 代码', 'Enter code first'));
    this.q('.run').disabled = true;
    await this.engine.run(code);
    if (this.area.value === code) {
      this.area.value = '';
      this.area.oninput();
    }
  }
  async stop() {
    if (!this.data?.verdict) {
      await this.engine.stop();
      toast(t('停止请求已接收，已撤销旧单元。', 'Halt accepted. Previous cell revoked.'));
    }
  }
  history() {
    const data = this.data,
      q = this.q;
    const latest = data.history.at(-1);
    if (this.lastCount === data.revision) return;
    this.lastCount = data.revision;
    q('.cell-count').textContent = data.history.length;
    const example = `print(robot.place('${state.data.tasks[data.task].pick}', '${state.data.tasks[data.task].tray}'))`;
    if (!latest) {
      q('.history').innerHTML =
        `<div class="starter"><h3>${t('运行一次抓放', 'Try a pick and place')}</h3>
        <p>${t('读取当前 RGB-D 图像，定位物体和托盘，分段完成抓取、搬运、松开与回位。', 'Measure the colored regions, then grasp, carry, release and return home.')}</p>
        <div class="example"><code>${example}</code><button class="small">${t('填入代码', 'Insert')}</button></div></div>`;
      q('.example button').onclick = () => {
        this.switchMode('python');
        this.area.value = example;
        this.area.oninput();
        this.area.focus();
      };
      return;
    }
    q('.history').innerHTML = data.history
      .map(
        (c, i) => `<article class="cell ${c.error ? 'error' : ''}">
      <header><b>[${i + 1}]</b> ${c.steps} ${t('步', 'steps')} · ${c.seconds} s <button class="small" data-edit="${i}">${t('重新编辑', 'Edit again')}</button></header>
      <pre>${esc(c.code)}</pre><pre class="output">${esc(c.output || (!c.error && !c.images.length ? t('无输出', 'No output') : ''))}</pre>
      ${c.error ? `<pre class="error-text">${esc(c.error)}</pre>` : ''}
      ${c.expired ? `<small>${t('较早的图片已释放', 'Earlier pictures expired')}</small>` : ''}
      <div class="cell-photos">${c.images.map((s, j) => `<button data-picture="${i},${j}"><img alt="look" src="data:image/jpeg;base64,${esc(s)}"></button>`).join('')}</div>
      </article>`,
      )
      .reverse()
      .join('');
    all('[data-edit]', this.el).forEach(
      (b) =>
        (b.onclick = () => {
          this.switchMode('python');
          this.area.value = data.history[b.dataset.edit].code;
          this.area.oninput();
          this.area.focus();
        }),
    );
    all('[data-picture]', this.el).forEach(
      (b) =>
        (b.onclick = () =>
          modal(
            'robot.look',
            `<img class="result-image" src="${esc($('img', b).src)}" alt="look">`,
          ).classList.add('wide')),
    );
  }
  async restart(next) {
    const { task, seed, layout } = this.data;
    const { ids } = await api('/work/start', { task, seed, layout: next ? layout + 1 : layout });
    this.engine.dispose();
    const list = this.ids.slice();
    list[this.index] = ids[0];
    $('#modal').close();
    location.hash = 'work/' + list.join(',');
  }
  verdict() {
    const r = this.data.verdict;
    const success = r.success;
    const labels = [
      [r.deposited, t('放置稳定', 'Deposit')],
      [r.others, t('未扰动其他物体', 'Other objects')],
      [r.home, t('张开并回位', 'Open and home')],
    ];
    modal(
      t('练习结果', 'Practice result'),
      `<div class="verdict ${success ? 'pass' : ''}"><strong>${success ? t('任务成功', 'Success') : t('未完成', 'Incomplete')}</strong>
      <span>${r.score} / 100 · ${r.steps} ${t('步', 'steps')}</span></div>
      <div class="checks">${labels.map(([ok, s]) => `<span class="badge ${ok ? 'good' : 'bad'}">${icon(ok ? 'check' : 'close', 14)} ${s}</span>`).join('')}</div>
      <p class="muted">MuJoCo · ${title(state.data.tasks[this.data.task])} · S${this.data.seed} / L${this.data.layout}</p>
      <div class="dialog-foot"><button id="stay">${t('留在这里', 'Stay')}</button><a class="button" href="#home/runs">${t('全部对局', 'Episodes')}</a>
      <button id="again">${t('重试', 'Retry')}</button><button id="next" class="primary" ${this.data.layout >= 49 ? 'disabled' : ''}>${t('下一布局', 'Next layout')}</button></div>`,
      true,
    );
    $('#stay').onclick = () => $('#modal').close();
    $('#again').onclick = () => this.restart(false);
    $('#next').onclick = () => this.restart(true);
  }
  async update() {
    const q = this.q;
    while (this.el.isConnected) {
      try {
        const data = await called(this.id, 'state' + (this.data ? '?since=' + this.lastCount : ''));
        if (!this.el.isConnected) return;
        const first = !this.data;
        data.history ??= this.data?.history || [];
        this.data = data;
        const spec = state.data.tasks[data.task];
        if (first) {
          q('.session-title b').textContent = title(spec);
          q('.session-title small').textContent = `MuJoCo · S${data.seed} / L${data.layout}`;
          q('.goal strong').textContent = t(
            spec.words,
            `Place the ${spec.pick} object in the ${spec.tray} tray, open and return home.`,
          );
          this.area.placeholder = "print(robot.state())\nrobot.look('overhead')";
          this.area.value = sessionStorage.getItem(stamp(this.id)) ?? '';
          this.area.oninput();
          this.snippets();
        }
        this.frames();
        const busy = data.busy || !['ready', 'halted'].includes(data.phase);
        q('.phase').textContent = phase(data.phase);
        q('.phase').className =
          'phase badge ' +
          (data.verdict
            ? data.verdict.success
              ? 'good'
              : 'bad'
            : data.phase === 'ready'
              ? 'good'
              : busy
                ? 'blue'
                : 'warn');
        q('.meter').textContent = `${data.seq ?? 0} / ${spec.steps} ${t('步', 'steps')}`;
        q('.finish').disabled = busy && !data.verdict;
        q('.finish').textContent = data.verdict ? t('查看结果', 'Result') : t('结束判分', 'Finish');
        q('.halt').disabled = !!data.verdict;
        if (data.xyz) {
          q('.position').textContent = data.xyz.map((x) => Math.round(x * 1000)).join(' / ');
          q('.gap').textContent = data.gap;
          q('.angle').textContent = 'RPY   ' + data.angles.map((x) => x + '°').join('   ');
        }
        all('[data-key]', this.el).forEach((b) => (b.disabled = busy));
        q('.run').disabled =
          busy || !this.engine.ready || !!this.engine.token || this.engine.starting === true;
        q('.kernel').textContent =
          this.engine.error ||
          (!this.engine.ready
            ? t('正在加载 Python…', 'Loading Python…')
            : data.busy
              ? t('执行中，可编写下一个单元', 'Running · write the next cell')
              : t('Python · 变量在本栏保留', 'Python · state persists'));
        q('.kernel').title = q('.kernel').textContent;
        q('.send').disabled = !!data.verdict;
        const info = data.inference;
        const metrics = info?.marks
          ? [
              `Input ${info.response_ms ?? '—'} ms · Model ${info.latency_ms ?? '—'} ms`,
              ...info.marks.map(
                ([i, k, v]) => `[${i}] ${k} ${typeof v === 'object' ? JSON.stringify(v) : v}`,
              ),
            ]
          : [];
        q('.messages').textContent = (
          metrics.length ? metrics : data.changes.map(([i, w]) => `[${i}] ${w}`)
        ).join('\n');
        this.history();
        if (data.error || data.phase === 'closed') {
          q('.loading').hidden = false;
          q('.loading').textContent = data.error || t('会话已关闭', 'Session closed');
          return;
        }
        if (data.verdict && !this.notified && !data.busy) {
          this.notified = true;
          this.engine.dispose();
          if (this.ids.length === 1 && !$('#modal').open) this.verdict();
          else toast(title(spec) + ' · ' + data.verdict.score + '/100');
          return;
        }
        await wait(document.hidden ? 2000 : busy && !data.verdict ? 110 : 470);
      } catch (e) {
        if (!this.el.isConnected) return;
        q('.phase').textContent = t('连接中断', 'Disconnected');
        q('.run').disabled = true;
        q('.kernel').textContent = e.message;
        await wait(1800);
      }
    }
  }
}

export function workspace(arg) {
  const ids = (arg || localStorage.getItem('rua-last') || '')
    .split(',')
    .filter((s) => /^[0-9a-f]{16}$/.test(s))
    .slice(0, 2);
  let panes = [],
    active = 0,
    disposed = false;
  async function open() {
    const live = await api('/work/list');
    if (disposed) return;
    const valid = [...new Set(ids.filter((id) => live.some((s) => s.id === id)))];
    if (!valid.length && live.length)
      valid.push((live.find((e) => !['closed', 'over', 'failed'].includes(e.phase)) || live[0]).id);
    if (!valid.length) {
      screen.innerHTML = `<div class="empty-start panel">${icon('terminal', 40)}<h2>${t('还没有打开对局', 'No active practice')}</h2><p>${t('从三路相机观察桌面，用代码或手动按键操作夹爪。', 'Use three cameras and control a gripper with Python or manual input.')}</p>
        <div class="row"><a href="#home/Practice" class="button">${t('选择练习', 'Pick a practice')}</a>
        <button class="primary" id="quick">${icon('play')} ${t('快速开始', 'Quick start')}</button></div>
        ${state.native ? `<a href="/sky/">RoboDojo · SkyRUA →</a>` : ''}</div>`;
      $('#quick').disabled = !state.data.tasks.orange_purple;
      $('#quick').onclick = async () => {
        const r = await api('/work/start', { task: 'orange_purple' });
        location.hash = 'work/' + r.ids[0];
      };
      return;
    }
    localStorage.setItem('rua-last', valid.join(','));
    const dual = valid.length === 2;
    screen.innerHTML = `<div class="work-wrap ${dual ? 'dual' : ''}"><div class="work-nav">
      <a href="#home/runs" class="back">${icon('back')} ${t('全部对局', 'All episodes')}</a>
      <span class="muted">${dual ? t('两栏独立执行，Esc 停止当前栏。', 'Independent programs. Esc halts the current side.') : t('本地练习 · 浏览器 Python · 单夹爪', 'Local practice · Browser Python · One gripper')}</span>
      ${dual ? `<button class="small danger" id="stop-all">${icon('stop', 13)} ${t('全部停止', 'Halt both')}</button>` : ''}
      <button class="small" id="toggle-dual">${icon('columns')} ${dual ? t('保留当前栏', 'Show active') : t('双栏操作', 'Two columns')}</button>
    </div><div class="stations">${valid.map((id, i) => column(i, id, dual)).join('')}</div></div>`;
    const select = (i) => {
      active = i;
      panes.forEach((p, j) => p.el.classList.toggle('focused', j === active));
    };
    panes = all('.workstation').map((el, i) => {
      const pane = new Pane(el, valid, i);
      el.onpointerdown = el.onfocusin = () => select(i);
      return pane;
    });
    select(0);
    if (dual) $('#stop-all').onclick = () => Promise.all(panes.map((p) => p.stop()));
    $('#toggle-dual').onclick = () => {
      if (dual) location.hash = 'work/' + valid[active];
      else pickSession(valid, 1, panes[0].data);
    };
  }
  const escKey = (e) => {
    if (e.key === 'Escape' && !e.repeat && !$('#modal').open) panes[active]?.stop();
  };
  document.addEventListener('keydown', escKey);
  open().catch(issue);
  return () => {
    disposed = true;
    document.removeEventListener('keydown', escKey);
  };
}
