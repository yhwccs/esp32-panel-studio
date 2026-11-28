const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const { readFile, mkdtemp, rm } = require('node:fs/promises');
const { existsSync } = require('node:fs');
const { once } = require('node:events');
const os = require('node:os');
const path = require('node:path');
const { setTimeout: wait } = require('node:timers/promises');

const chromePath = process.env.CHROME_PATH || (process.platform === 'win32'
  ? path.join(process.env.ProgramFiles, 'Google/Chrome/Application/chrome.exe')
  : process.platform === 'darwin' ? '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' : '/usr/bin/chromium');

const editorAssets = new Map([
  ['/', ['index.html', 'text/html']],
  ['/styles.css', ['styles.css', 'text/css']],
  ['/app.js', ['app.js', 'text/javascript']],
  ['/preview-pixels.css', ['preview-pixels.css', 'text/css']],
  ['/preview-pixels.js', ['preview-pixels.js', 'text/javascript']],
  ['/fonts/panel-settings.woff2', ['fonts/panel-settings.woff2', 'font/woff2']],
]);

function editorAsset(pathname) {
  return editorAssets.get(pathname);
}

async function openEditor(t, url) {
  const profile = await mkdtemp(path.join(os.tmpdir(), 'panel-browser-test-'));
  const browser = spawn(chromePath, ['--headless=new','--disable-gpu','--no-first-run','--disable-background-networking',
    '--disable-extensions','--remote-debugging-port=0','--user-data-dir=' + profile, 'about:blank'], {windowsHide:true, stdio:'ignore'});
  const closed = once(browser, 'close');
  t.after(async () => {
    browser.kill();
    await closed;
    if (path.dirname(profile) === os.tmpdir() && path.basename(profile).startsWith('panel-browser-test-')) {
      await rm(profile, {recursive:true, force:true, maxRetries:8, retryDelay:150});
    }
  });
  let port;
  for (let i=0; i<100 && !port; i++) {
    try { port = (await readFile(path.join(profile,'DevToolsActivePort'),'utf8')).split('\n')[0]; }
    catch { await wait(80); }
  }
  assert.ok(port, 'Chrome started its debugging endpoint');
  const targets = await (await fetch('http://127.0.0.1:' + port + '/json/list')).json();
  const socket = new WebSocket(targets.find(entry => entry.type === 'page').webSocketDebuggerUrl);
  await once(socket, 'open');
  t.after(() => socket.close());
  const requests = new Map();
  let sequence = 0;
  socket.addEventListener('message', event => {
    const message = JSON.parse(event.data);
    const pending = requests.get(message.id);
    if (!pending) return;
    requests.delete(message.id);
    if (message.error) pending.reject(Error(message.error.message));
    else pending.resolve(message.result);
  });
  function call(method, params) {
    return new Promise((resolve,reject) => {
      requests.set(++sequence, {resolve,reject});
      socket.send(JSON.stringify({id:sequence, method, params}));
    });
  }
  async function evaluate(expression) {
    const result = await call('Runtime.evaluate', {expression, returnByValue:true});
    assert.ok(!result.exceptionDetails, result.exceptionDetails?.text);
    return result.result.value;
  }

  await call('Page.navigate', {url});
  let ready = false;
  for (let i=0; i<100 && !ready; i++) {
    ready = await evaluate('!!document.querySelector("#preview-image img, #preview-image canvas")');
    if (!ready) await wait(50);
  }
  assert.ok(ready);
  return {call, evaluate};
}

module.exports = {editorAsset, openEditor, chromeAvailable: existsSync(chromePath)};
