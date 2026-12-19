import { $, screen, state, api, t, esc, icon, modal, copy, issue, toast } from './shared.js';
import { lobby } from './lobby.js';
import { workspace } from './workspace.js';
import { replay, comparison } from './evidence.js';

let cleanup = () => {};
const nav = () => [
  ['home', 'home', t('任务大厅', 'Tasks')],
  ['work', 'terminal', t('操作台', 'Workspace')],
  ['replay', 'film', t('实验回放', 'Replay')],
  ['scores', 'chart', t('榜单对照', 'Benchmark')],
];

function renderNav(tab) {
  $('#mainnav').innerHTML = nav()
    .map(
      ([key, glyph, title]) =>
        `<a href="#${key}" ${tab === key ? 'aria-current="page"' : ''}>${icon(glyph)}${title}</a>`,
    )
    .join('');
  $('#guide').innerHTML = icon('book') + t('使用说明', 'Guide');
  $('#prompt').innerHTML = icon('prompt') + t('提示词', 'Prompt');
  $('#lang').textContent = t('EN', '中文');
  $('#mode').innerHTML = `<i class="led"></i>${state.native ? 'SkyRUA' : t('本地模式', 'Local')}`;
  document.documentElement.lang = state.en ? 'en' : 'zh-CN';
  document.title = 'Agent-RUA · ' + nav().find((r) => r[0] === tab)[2];
}

export function help(which = 'how') {
  const d = state.data;
  if (which === 'connect') {
    const dlg = modal(
      t('连接 RoboDojo 仿真', 'Connect to RoboDojo'),
      `<div class="prose">
      <p>${t('42 个任务来自 RoboDojo。要运行 X5 双臂、完整 Python 会话和原生判分，请在有仿真资产的 Linux 主机启动 SkyRUA。', 'Start SkyRUA on a Linux machine with RoboDojo assets for all 42 tasks, the X5 simulator, Python and native judging.')}</p>
      <h3>1 / SkyRUA</h3>
      <pre>bash scripts/board.sh --gpus 0 --port 28960</pre>
      <p>${t('若在另一台机器运行，先将端口转发到本机回环地址。可用 --skyrua-key-file 指向本机密钥文件。', 'For a remote machine forward the port to localhost. For a protected board pass --skyrua-key-file.')}</p>
      <h3>2 / Agent-RUA</h3><pre>python scripts/rua_board/serve.py --skyrua-port 28960</pre>
      <p>${t('当前会话只接入仿真。离线时也能操作本地 MuJoCo 练习和浏览已归档的实验。', 'Only simulation sessions are supported. Local MuJoCo and archived experiments work offline.')}</p>
      <a class="inline-link" target="_blank" rel="noopener" href="https://github.com/HexaFuture/SkyRUA/blob/9001bffa68fed6a77edb6bc1f160d4d0c47912e9/README_zh.md">SkyRUA · ${t('完整配置', 'Setup')} ${icon('link', 15)}</a>
      </div><div class="dialog-foot"><button id="practice-now" class="primary">${t('去本地练习', 'Try local practice')} ${icon('arrow')}</button></div>`,
    );
    $('#practice-now').onclick = () => {
      dlg.close();
      location.hash = 'home/Practice';
    };
    return;
  }
  if (which === 'prompt') {
    const words = t(
      '打开 Agent-RUA，选择本地练习。读本局目标和相机画面，使用 robot.regions() 确认物体和托盘。先测量，再执行。每次移动后复看图像，若目标不明确就停止。任务结束时根据实际判分报告，区分练习与 RoboDojo。',
      'Open Agent-RUA and select a practice. Read the goal and camera images. Check the object and tray with robot.regions(). Measure before acting. Inspect the camera after each movement and stop on uncertainty. Report the verdict and distinguish practice from RoboDojo.',
    );
    modal(
      t('提示词与接口', 'Prompt and API'),
      `<div class="prose"><h3>${t('给浏览器智能体', 'For a browser agent')}</h3><pre>${esc(words)}</pre>
      <button id="copy-prompt">${icon('copy')} ${t('复制提示词', 'Copy prompt')}</button>
      <h3>${t('本地单爪练习', 'Local single gripper')} · Python</h3>
      <pre>print(robot.state())
print(robot.regions())
p = robot.to_world('overhead', (125, 202))
print(p.xyz)
print(robot.to_pixel(p.xyz, 'overhead'))
robot.look('wrist')
print(robot.goto(by=(0, 0, 0.02), dry_run=True))</pre>
      <p>${t('位置用米，角度用度，图像原点在左上。dry_run 只检查工作空间。place 根据当前 RGB-D 区域定位并执行抓放。', 'Positions are in metres, angles in degrees. Pixels start at top left. dry_run checks workspace limits only. Local place uses RGB-D regions and a composite skill.')}</p>
      <h3>RoboDojo · SkyRUA</h3>
      <p>${t('双臂接口区分 left 和 right。完整提示词、相机和动作说明跟随后端版本，进入仿真对局后查看。', 'The two-arm API uses left and right. Open a connected episode for the exact prompt and its camera and action guide.')}</p>
      <pre>robot.look('head', grid=True)
print(robot.to_world('head', (320, 240)))</pre></div>`,
    );
    $('#copy-prompt').onclick = () => copy(words);
    return;
  }
  modal(
    t('使用说明', 'User guide'),
    `<div class="prose">
    <h3>${t('从本机开始', 'Start here')}</h3>
    <ol><li>${t('在任务大厅选一个本地练习，选种子和布局。双栏打开连续的两个布局，每栏也可以分别换题。', 'Choose a practice, seed and layout. Dual mode opens consecutive layouts. You can change either task.')}</li>
    <li>${t('切换相机，点击原图把相机名和像素坐标填到代码光标处。点图不会产生运动。', 'Switch cameras and click to insert pixels at the cursor. Clicking alone never moves the gripper.')}</li>
    <li>${t('用快捷指令或自己写 Python，按 Ctrl + Enter 执行。每一栏的变量独立，重新加载网页或停止本地代码会清空变量。', 'Write Python or use snippets. Ctrl + Enter runs the focused editor. Variables are independent per column. Stopping or reloading clears the practice interpreter.')}</li>
    <li>${t('Esc 停止当前栏。点「结束判分」可以提前结束。仿真停止不能代替硬件急停。', 'Esc halts the active column. Finish judges early. A simulation halt cannot serve as a hardware emergency stop.')}</li></ol>
    <h3>${t('三种不同的证据', 'Three data sources')}</h3>
    <p>${t('本地练习使用仓库的 MuJoCo 场景。RoboDojo 对局使用 SkyRUA 仿真后端。第六阶段回放只读，原生结果按原要求判定，途中改口按更改后的要求另行验收。', 'Practice runs the repository MuJoCo table. RoboDojo uses SkyRUA. Stage 6 replays are read-only. Revised instructions and native verdicts are independent.')}</p>
    <p>${t('浏览器 Python 在本机 Worker 中运行。请只运行你信任的代码。文本改口需要通过 --model 接入已验证的本地模型。', 'Browser Python runs in a local worker. Use trusted code. For text revisions configure a verified model with --model.')}</p>
    <p>${esc(d.notice)} ${d.runtime ? '' : t('本地 Python 尚未准备好，请运行 python scripts/rua_board/prepare.py。', 'Prepare local Python with python scripts/rua_board/prepare.py.')}</p>
    <button id="connect">${icon('link')} ${t('连接 RoboDojo', 'Connect RoboDojo')}</button>
    <p class="muted">Agent-RUA · Stage 6 / <a href="/ui/credits.html" target="_blank" rel="noopener">${t('开源声明与数据来源', 'Credits and sources')}</a></p></div>`,
  );
  $('#connect').onclick = () => help('connect');
}

function route() {
  if (!state.data) return;
  if (screen.className) $('#toast').hidden = true;
  cleanup();
  cleanup = () => {};
  $('#modal').close();
  const [page, arg, ext] = location.hash.slice(1).split('/');
  const tab = nav().some((r) => r[0] === page) ? page : 'home';
  renderNav(tab);
  screen.className = tab;
  screen.innerHTML = '';
  window.scrollTo(0, 0);
  const result = { home: lobby, work: workspace, replay, scores: comparison }[tab](arg, ext);
  if (typeof result === 'function') cleanup = result;
}
async function init() {
  state.data = await api('/work/init');
  if (state.data.native) {
    try {
      state.native = await api('/api/tasks');
    } catch (e) {
      toast(e.message);
    }
  }
  $('#guide').onclick = () => help();
  $('#prompt').onclick = () => help('prompt');
  $('#lang').onclick = () => {
    state.en = !state.en;
    localStorage.setItem('board_lang', state.en ? 'en' : 'zh');
    route();
  };
  $('#modal').addEventListener('click', (e) => {
    if (e.target.id === 'modal') e.target.close();
  });
  window.addEventListener('hashchange', route);
  window.addEventListener('unhandledrejection', (e) => issue(e.reason));
  route();
}
init().catch((e) => {
  screen.innerHTML = `<p class="empty">${esc(e.message)}</p>`;
});
