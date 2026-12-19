// Each practice session owns a browser-only CPython runtime. The host receives
// typed simulator calls, never an instruction to run arbitrary Python.
import { loadPyodide } from '/runtime/pyodide.mjs';

let token, id, pictures, stdout, stderr;
const write = (s, msg) => (s.length > 16000 ? s : s + msg + '\n');
const ready = (async function () {
  const py = await loadPyodide({
    indexURL: new URL('/runtime/', location.href).href,
    stdout: (line) => (stdout = write(stdout || '', line)),
    stderr: (line) => (stderr = write(stderr || '', line)),
  });
  const setup = await fetch('/ui/robot.py');
  if (!setup.ok) throw Error('无法读取本地仿真接口');
  py.registerJsModule('table_api', { invoke });
  py.runPython(await setup.text());
  return py;
})();
ready.then(() => postMessage({ ready: true })).catch((e) => postMessage({ failed: String(e) }));

function invoke(op, payload) {
  const req = new XMLHttpRequest();
  req.open('POST', '/work/' + id + '/invoke', false);
  req.setRequestHeader('Content-Type', 'application/json');
  req.send(JSON.stringify({ token, op, args: JSON.parse(payload) }));
  let r = JSON.parse(req.responseText);
  if (req.status !== 200) return JSON.stringify({ error: r.error || req.statusText });
  if (op === 'look') {
    if (pictures.length >= 8) return JSON.stringify({ error: '每个单元最多附带 8 张图' });
    pictures.push(r.value.jpg);
    delete r.value.jpg;
  }
  return JSON.stringify(r);
}

self.onmessage = async ({ data }) => {
  const py = await ready;
  ({ token, id } = data);
  stdout = stderr = '';
  pictures = [];
  try {
    let result = await py.runPythonAsync(data.code);
    if (result !== undefined && result !== null) {
      stdout = write(stdout, String(result));
      result?.destroy?.();
    }
  } catch (e) {
    stderr = write(
      stderr,
      String(e)
        .replace(/^PythonError:\s*/, '')
        .split('File "<exec>"')
        .pop(),
    );
  }
  postMessage({
    token,
    output: stdout.slice(0, 16000),
    error: stderr.slice(-3000),
    images: pictures,
  });
};
