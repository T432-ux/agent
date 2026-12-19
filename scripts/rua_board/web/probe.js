import { $, all, screen, t, esc, icon, api } from './shared.js';

// Read-only counterexample. The body transforms belong to an independent
// evaluator. These values are never an observation of a practice session.
function graph(rows, key, step, max, limit, ink) {
  const x = (i) => 40 + i * 68,
    y = (n) => 128 - (Number(n) * 104) / max;
  const points = rows.map((r, i) => [x(i), y(r[key])]);
  const line = points.map((v) => v.join(',')).join(' ');
  const label = t('时刻', 'Time');
  return `<svg viewBox="0 0 475 156" aria-hidden="true" class="curve">
    ${[max, max / 2, 0]
      .map(
        (n) => `<path d="M40 ${y(n)} H448" stroke="#e1e8f1"/>
      <text x="29" y="${y(n) + 4}" text-anchor="end">${n}</text>`,
      )
      .join('')}
    <path d="M40 ${y(limit)} H448" stroke="#ad5a11" stroke-dasharray="5 4" opacity=".8"/>
    <path d="M${x(step)} 14 V128" stroke="${ink}" stroke-dasharray="2 3"/>
    <polyline fill="none" stroke="${ink}" stroke-width="2.4" points="${line}" stroke-linejoin="round"/>
    ${points
      .map(
        (
          [xx, yy],
          i,
        ) => `<g><title>${label} ${rows[i].ms} ms · ${Number(rows[i][key]).toFixed(3)} mm</title>
      <circle cx="${xx}" cy="${yy}" r="${step === i ? 5 : 3.2}" stroke="${ink}" stroke-width="2.2" fill="${step === i ? ink : 'white'}"/>
      <text x="${xx}" y="148" text-anchor="middle" class="${step === i ? 'selected' : ''}">${rows[i].ms}</text></g>`,
      )
      .join('')}
    </svg>`;
}
export function probe() {
  const abort = new AbortController();
  const cases = {
    steady: t('稳定保持', 'Steady'),
    dim: t('调暗照明', 'Dimmed'),
    background: t('同色背景', 'Distractor'),
    slip: t('低摩擦', 'Low friction'),
    drop: t('更低摩擦', 'Lowest friction'),
    mixed: t('低摩擦 + 同色', 'Combined'),
  };
  const pieces = {
    orange: t('橙色方块', 'Orange block'),
    green: t('绿色圆柱', 'Green cylinder'),
    blue: t('蓝色方块', 'Blue block'),
  };
  const labels = {
    steady: t('未施加扰动，保持原有接触条件。', 'No intervention. Original contacts maintained.'),
    dim: t('降低光照强度，手指摩擦不变。', 'Lights dimmed. Finger friction unchanged.'),
    background: t(
      '将与持物同色的物体放在后方，手指摩擦不变。',
      'An object of matching colour appears behind the grasp. Friction unchanged.',
    ),
    slip: t('手指滑动摩擦系数降至 0.023。', 'Finger sliding friction reduced to 0.023.'),
    drop: t('手指滑动摩擦系数降至 0.010。', 'Finger sliding friction reduced to 0.010.'),
    mixed: t(
      '手指滑动摩擦系数降至 0.023，同时加入同色背景物。',
      'Friction reduced to 0.023 with a matching distractor.',
    ),
  };
  screen.innerHTML = `<div class="page-wrap probe-wrap">
    <div class="page-title">
      <div><h1>${t('物体滑了，夹爪知道吗？', 'Can a gripper tell when an object slips?')}</h1>
        <p>MuJoCo · ${t('独立单爪仿真 · 36 条轨迹 · 50 毫秒一次采样 · 与榜单分开', 'Single gripper · 36 traces · 50 ms intervals · excluded from benchmark results')}</p></div>
      <div class="row replay-tools">
        <a href="#scores" class="button">${icon('back', 15)} ${t('榜单对照', 'Benchmark')}</a>
        <a class="button primary" href="/probe/measurements.csv" download="grip-measurements.csv">${icon('save', 15)} ${t('下载测量值', 'Download CSV')}</a>
      </div>
    </div>
    <div class="panel probe-tools">
      <div class="seg">${Object.entries(cases)
        .map(([k, v]) => `<button data-case="${k}">${v}</button>`)
        .join('')}</div>
      <div class="row">
        <select id="piece" aria-label="${t('物体', 'Object')}">${Object.entries(pieces)
          .map(([k, v]) => `<option value="${k}">${v}</option>`)
          .join('')}</select>
        <select id="yaw" aria-label="${t('初始偏航', 'Initial yaw')}"><option value="0">−0.18 rad</option><option value="1">+0.18 rad</option></select>
      </div>
    </div>
    <div id="probe-state" class="loading">${t('正在读取轨迹…', 'Reading measurements…')}</div>
    <div id="probe-body" hidden>
      <div class="probe-grid">
        <section class="panel probe-views">
          <header class="panel-head"><h2>${t('腕部相机', 'Wrist camera')}</h2><span class="badge blue">${t('固定夹持指令', 'Constant command')}</span></header>
          <p id="intervention"></p>
          <div class="probe-pair">${['base', 'now']
            .map(
              (k, i) => `<figure>
            <div class="frame-clip"><img alt="${t('腕图', 'Wrist')}" id="probe-${k}"></div>
            <figcaption>${i ? t('当前时刻', 'Selected frame') : t('扰动前', 'Before')} <b>${i ? '<output for="probe-step" id="probe-time"></output>' : '0 ms'}</b></figcaption>
          </figure>`,
            )
            .join('')}</div>
          <div class="probe-play">
            <button class="icon-only" id="step-prev" aria-label="${t('上一帧', 'Previous')}">${icon('prev', 15)}</button>
            <input type="range" min="0" max="6" step="1" value="2" aria-label="${t('采样帧', 'Sample')}" id="probe-step">
            <button class="icon-only" id="step-next" aria-label="${t('下一帧', 'Next')}">${icon('next', 15)}</button>
          </div>
          <div id="signals" aria-live="polite"></div>
          <p class="fine-print">${t('在腕图中找最大同色连通区域，和起始帧比较。像素亮度差会受照明影响。遮挡和同色背景也可能改变区域。', 'Compare the largest connected colour mask with frame zero. Lighting affects RGB differences. Occlusion and distractors can change the mask.')}</p>
        </section>
        <section class="panel probe-curves">
          <div id="down-plot"></div><div id="gap-plot"></div>
        </section>
      </div>
      <section class="panel probe-note">
        <div><h2>${t('这一组发生了什么', 'What happened here')}</h2><p id="probe-summary"></p></div>
        <div><h2>${t('哪些结论可以用', 'How to read this')}</h2>
          <p>${t('运动真值只供离线核验。4 mm 来自练习的放置高度容差。净开度小于 16 mm 对应练习的失持条件。本实验固定指令，离线检查条件，没有执行保护动作。', 'Motion is evaluator-only. The 4 mm mark comes from the practice placement tolerance. A gap below 16 mm corresponds to the practice loss guard. We checked both offline and kept the command fixed.')}</p></div>
      </section>
    </div></div>`;
  let condition = 'slip';
  const picker = $('#piece'),
    yaw = $('#yaw'),
    slider = $('#probe-step'),
    note = $('#probe-state');
  const buttons = all('button[data-case]');
  const plus = $('#step-next'),
    minus = $('#step-prev');
  function start(data) {
    let records = [];
    function draw() {
      const step = Number(slider.value);
      const r = records[step];
      const val = (key, n = 2) => (r[key] === '' ? '—' : Number(r[key]).toFixed(n));
      const signal = (title, value) => `<div><span>${title}</span><b>${value}</b></div>`;
      plus.disabled = step === 6;
      minus.disabled = step === 0;
      $('#probe-now').style.transform = `translateX(-${(100 * step) / 7}%)`;
      $('#probe-time').value = r.ms + ' ms';
      $('#signals').innerHTML =
        signal(t('开度变化', 'Gap change'), val('gap_delta_mm', 3) + ' mm') +
        signal(t('区域交并比', 'Mask IoU'), val('mask_iou', 3)) +
        signal(t('质心移动', 'Centroid shift'), val('center_px') + ' px') +
        signal(t('RGB 平均绝对差', 'RGB mean abs. diff.'), val('rgb_mae'));
      const plot = (title, mark, key, max, threshold, ink) => `<div class="panel-head">
        <h2>${title}</h2><b style="color:${ink}">${val(key)} mm</b></div>
        <div class="probe-legend"><i></i>${mark}<span>mm · ms</span></div>
        ${graph(records, key, step, max, threshold, ink)}`;
      $('#down-plot').innerHTML = plot(
        t('相对手部下移 · 真值', 'Down in hand frame · truth'),
        t('4 mm 诊断参照', '4 mm reference'),
        'down_mm',
        140,
        4,
        '#205fc7',
      );
      $('#gap-plot').innerHTML = plot(
        t('指尖净开度 · 读数', 'Net gap · encoder'),
        t('16 mm 失持界限', '16 mm loss boundary'),
        'gap_mm',
        60,
        16,
        '#097867',
      );
    }
    function select() {
      buttons.forEach((b) => {
        b.classList.toggle('on', b.dataset.case === condition);
        b.setAttribute('aria-pressed', b.dataset.case === condition);
      });
      records = data.filter(
        (v) =>
          v.item === picker.value &&
          v.condition === condition &&
          Number(v.yaw_rad) === (yaw.value === '0' ? -0.18 : 0.18),
      );
      if (records.length !== 7) throw Error(t('测量记录不完整', 'Missing measurements'));
      $('#intervention').textContent = labels[condition];
      for (const img of all('.frame-clip img'))
        img.src = `/probe/${picker.value}-${yaw.value}-${condition}.jpg`;
      const early = records.find((r) => Number(r.down_4mm)),
        late = records.find((r) => Number(r.gap_guard));
      $('#probe-summary').textContent =
        early && late
          ? t(
              `到 ${early.ms} ms 已经下滑至少 4 mm。开度条件在 ${late.ms} ms 首次触发。按采样时刻算，两个信号相差 ${late.ms - early.ms} ms。拖动滑块可以对照这期间的腕图。`,
              `The first sample beyond 4 mm is at ${early.ms} ms. The gap condition first holds at ${late.ms} ms, ${late.ms - early.ms} ms later. Scrub to inspect the intervening frames.`,
            )
          : t(
              '在这 300 ms 的采样中，物体下移始终小于 4 mm，开度条件也没有触发。切换光照和低摩擦，比较亮度差与轮廓的变化。',
              'In this 300 ms window the drop stayed under 4 mm and the gap guard remained off. Switch lighting or friction to compare intensity and contours.',
            );
      draw();
    }
    buttons.forEach(
      (b) =>
        (b.onclick = () => {
          condition = b.dataset.case;
          select();
        }),
    );
    picker.onchange = yaw.onchange = select;
    slider.oninput = draw;
    minus.onclick = () => {
      slider.stepDown();
      draw();
    };
    plus.onclick = () => {
      slider.stepUp();
      draw();
    };
    select();
    note.hidden = true;
    $('#probe-body').hidden = false;
  }
  api('/work/probe', undefined, abort.signal)
    .then((data) => {
      if (!abort.signal.aborted) start(data);
    })
    .catch((e) => {
      note.innerHTML = esc(e.message);
    });
  return () => abort.abort();
}
