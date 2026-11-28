// Run from the project root with Node 22+ and the project's Python dependencies.
const {test} = require('node:test');
const assert = require('node:assert/strict');
const {spawn} = require('node:child_process');
const {existsSync} = require('node:fs');
const {once} = require('node:events');
const {mkdtemp, rm} = require('node:fs/promises');
const {createInterface} = require('node:readline');
const {setTimeout: wait} = require('node:timers/promises');
const os = require('node:os');
const path = require('node:path');
const {openEditor, chromeAvailable} = require('./editor_browser.cjs');

test('quota card styles survive editing, page moves, save and reload', {
  timeout: 30000, skip: !chromeAvailable && 'Set CHROME_PATH to run the Chromium test'
}, async t => {
  const cwd = path.join(__dirname, '..');
  const dir = await mkdtemp(path.join(os.tmpdir(), 'panel-quota-style-'));
  const venv = path.join(cwd, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
  const python = process.env.PANEL_TEST_PYTHON || (existsSync(venv) ? venv : 'python');
  const script = [
    'import json, sys, threading',
    'from pathlib import Path',
    'from desktop.server import Handler, Studio, ThreadingHTTPServer',
    'server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)',
    'server.studio = Studio(Path(sys.argv[1]))',
    // This scenario starts from a user's existing five-page layout and adds several pages.
    'server.studio.layout = {"pages": [p for p in server.studio.layout["pages"] if p["type"] == "metrics" or p.get("providers", [None])[0] in ("codex", "claude", "minimax", "antigravity")]}',
    'def feed_test_windows():',
    '    for line in sys.stdin.buffer:',
    '        with server.studio.lock:',
    '            server.studio.accounts.update(json.loads(line))',
    '        print("updated", flush=True)',
    'threading.Thread(target=feed_test_windows, daemon=True).start()',
    'print(server.server_port, flush=True)',
    'server.serve_forever()'
  ].join('\n');
  // Only start the isolated HTTP handler. No serial, Wi-Fi or account collectors.
  const backend = spawn(python, ['-u','-c',script,dir], {cwd, windowsHide:true, stdio:['pipe','pipe','inherit']});
  const closed = once(backend, 'close');
  t.after(async () => {
    backend.kill();
    await closed;
    if (path.dirname(dir) === os.tmpdir() && path.basename(dir).startsWith('panel-quota-style-')) {
      await rm(dir, {recursive:true, force:true});
    }
  });
  const output = createInterface({input:backend.stdout});
  const [port] = await Promise.race([once(output, 'line'), closed.then(() => {throw Error('Isolated backend exited');})]);
  const url = 'http://127.0.0.1:' + port;
  const {call, evaluate} = await openEditor(t, url);
  const q = selector => 'document.querySelector(' + JSON.stringify(selector) + ')';
  const click = selector => evaluate(q(selector) + '.click()');
  const select = (selector, value) => evaluate(`{const e=${q(selector)};e.value=${JSON.stringify(value)};e.dispatchEvent(new Event("change"));}`);
  const style = (row, value) => click(row + ' .quota-style input[value="' + value + '"]');
  const selected = row => evaluate(q(row + ' .quota-style input:checked') + '?.value');
  const card = index => '[data-index="' + index + '"]';
  const tab = index => '.page-tab:nth-child(' + (index+1) + ')';
  const newest = async () => (await (await fetch(url + '/api/state')).json()).layout;
  async function until(expression) {
    for (let n=0; n<100; n++) {
      if (await evaluate(expression)) return;
      await wait(40);
    }
    assert.fail(expression);
  }
  async function save() {
    await click('#save-layout');
    await until(q('#save-layout') + '.disabled && !state.savingLayout && !document.querySelector("#dirty-text").textContent');
  }

  assert.equal(await evaluate('document.querySelectorAll(".quota-style").length'), 0);
  await select(card(0) + ' .metric-source', 'codex_primary');
  assert.equal(await selected(card(0)), 'bar');
  await style(card(0), 'number');
  await select(card(0) + ' .metric-source', 'claude_secondary');
  assert.equal(await selected(card(0)), 'number');
  await click('[aria-label="第 1 个指标下移"]');
  assert.equal(await selected(card(1)), 'number');
  await select(card(1) + ' .metric-source', 'network');
  assert.equal(await evaluate('document.querySelectorAll(".quota-style").length'), 0);
  await save();
  assert.ok(!(await newest()).pages[0].cards.some(c => 'style' in c));

  await click(tab(1));
  assert.equal(await selected('.account-row'), 'bar'); // Legacy account without overrides.
  await style('.account-row', 'ring');
  await click('#add-card');
  assert.equal(await selected(card(0)), 'ring');
  await select(card(1) + ' .metric-source', 'minimax_week');
  await style(card(1), 'number');
  await save();
  assert.deepEqual((await newest()).pages[1].items.map(i => i.style), ['ring','number']);
  await style(card(1), 'bar');
  await click('#undo');
  assert.equal(await selected(card(1)), 'number');

  await select(card(0) + ' .move-card', 'new');
  assert.equal(await selected('.account-row'), 'ring');
  await click('#add-account');
  await style(card(1), 'number');
  await click('[aria-label="Claude Code上移"]');
  await save();
  const accountPage = (await newest()).pages[2];
  assert.deepEqual(accountPage.providers, ['claude', 'codex']);
  assert.equal(accountPage.overrides.codex.style, 'ring');
  assert.equal(accountPage.overrides.claude.style, 'number');

  await call('Page.reload', {});
  await until('performance.getEntriesByType("navigation")[0]?.type==="reload" && document.querySelectorAll(".page-tab").length===6');
  await click(tab(2));
  assert.equal(await selected(card(0)), 'number');
  assert.equal(await selected(card(1)), 'ring');
  await style(card(1), 'bar');
  await save();
  assert.equal((await newest()).pages[2].overrides?.codex?.style, undefined);
  assert.equal((await newest()).pages[2].overrides.claude.style, 'number');

  const five = 'codex:main:300m';
  const week = 'codex:main:10080m';
  const other = 'codex:agent:300m';
  const later = 'codex:agent:10080m';
  const win = (id, label, percent) => ({id,label,percent,reset:'',detail:''});
  const initial = [win(five,'5 小时',0), win(week,'周额度',63), win(other,'Agent · 5 小时',17)];
  async function setReadings(windows) {
    const acknowledged = once(output, 'line');
    backend.stdin.write(JSON.stringify({codex:{label:'ChatGPT / Codex',plan:'Plus',windows,status:windows.length?'已读取':'账号离线'}}) + '\n');
    await acknowledged;
    await call('Runtime.evaluate', {expression:'poll()', awaitPromise:true});
  }
  const account = '.account-row[data-provider="codex"]';
  const line = id => account + ' .account-window[data-window-id="' + id + '"]';
  const ids = () => evaluate('Array.from(document.querySelectorAll('+JSON.stringify(account+' .account-window')+'),row=>row.dataset.windowId)');
  const readRules = async () => (await newest()).pages[2].overrides.codex.windowRules;
  await setReadings(initial);
  await until(q(line(week)) + ' !== null');
  assert.deepEqual(await ids(), [five,week,other]);
  assert.equal(await evaluate(q(line(five) + ' .window-preview strong') + '.textContent'), '0% 剩余');
  await select(line(week) + ' .window-style','number');
  await click(line(five) + ' .window-visible');
  await click(line(week) + ' .card-tools button:first-child');
  await save();
  assert.deepEqual(await ids(), [week,five,other]);
  const configured = await readRules();
  assert.deepEqual(configured.map(r=>[r.id,r.visible ?? true,r.style ?? null]), [
    [week,true,'number'],[five,false,null],[other,true,null]
  ]);
  assert.equal(configured[0].label,'周额度');
  assert.equal((await newest()).pages[2].overrides.claude.windowRules,undefined);
  await style(account, 'ring');
  assert.equal(await evaluate(q(line(five) + ' .window-preview') + '.dataset.style'),'ring');
  async function centeredRing(id, value) {
    const geometry = await evaluate(`(() => {
      const preview = ${q(line(id) + ' .window-preview')};
      const text = preview.querySelector('strong');
      const range = document.createRange();
      range.selectNodeContents(text);
      const label = range.getBoundingClientRect(), circle = preview.querySelector('.window-meter').getBoundingClientRect();
      return {size:circle.width, dx:label.x+label.width/2-circle.x-circle.width/2,
        dy:label.y+label.height/2-circle.y-circle.height/2, fits:label.width <= circle.width-12,
        value:text.textContent, accessible:preview.getAttribute('aria-label')};
    })()`);
    assert.ok(geometry.size >= 48 && geometry.size <= 66);
    assert.ok(Math.abs(geometry.dx) <= 1 && Math.abs(geometry.dy) <= 2 && geometry.fits, JSON.stringify(geometry));
    assert.equal(geometry.value, value + '%');
    assert.ok(geometry.accessible.includes('剩余 ' + value + '%'));
  }
  await centeredRing(five,0);
  await centeredRing(other,17);
  await setReadings([initial[0],initial[1],{...initial[2],percent:99.99}]);
  await until(q(line(other)+' .window-preview strong')+'.textContent==="99.99%"');
  await centeredRing(other,99.99);
  assert.equal(await evaluate(q(line(week) + ' .window-preview') + '.dataset.style'),'number');
  await save();

  await setReadings([initial[0],initial[1],{...initial[2],percent:null,detail:'不限量'}]);
  await until(q(line(other)+' .window-preview strong')+'.textContent==="不限量"');
  assert.ok(await evaluate(q(line(other)+' .window-meter')+'.hidden'));
  assert.ok(!await evaluate(q(line(other)+' .window-preview')+'.classList.contains("ring-reading")'));

  // Refresh replaces data while a select has focus. The same DOM node stays usable.
  await evaluate('window.activeWindowStyle=' + q(line(week) + ' .window-style') + ';window.activeWindowStyle.focus()');
  await setReadings([win(week,'更新的周窗口',0), win(later,'Agent · 周额度',48)]);
  await until(q(line(later)) + ' !== null');
  assert.equal(await evaluate('document.activeElement===window.activeWindowStyle'),true);
  assert.deepEqual(await ids(),[week,five,other,later]);
  assert.equal(await evaluate(q(line(five) + ' .window-name') + '.textContent'),'5 小时');
  assert.equal(await evaluate(q(line(five) + ' .window-preview strong') + '.textContent'),'暂未返回');
  assert.equal(await evaluate(q(line(later) + ' .window-visible') + '.checked'),true);
  await setReadings([]);
  await until(q(account + ' .window-status') + '.textContent==="账号离线"');
  await evaluate('window.beforeOfflineReload=true');
  await call('Page.reload',{});
  await until('!window.beforeOfflineReload && document.querySelectorAll(".page-tab").length===6 && document.querySelector("#screen img")');
  await click(tab(2));
  await until(q(line(five)) + ' !== null');
  assert.equal(await evaluate(q(line(five)+' .window-name')+'.textContent'),'5 小时');
  assert.equal(await evaluate(q(line(five)+' .window-visible')+'.checked'),false);
  await setReadings(initial);
  await until(q(line(week)+' .window-preview strong')+'.textContent==="63% 剩余"');
  await click(account + ' .reset-windows');
  assert.deepEqual(await ids(),[five,week,other]);
  await click('#undo');
  assert.deepEqual(await ids(),[week,five,other]);
  await select(account+' .move-card','new');
  assert.deepEqual(await ids(),[week,five,other]);
  await click('#add-card');
  await select(account+' .account-source','minimax');
  assert.equal(await evaluate('document.querySelectorAll(".account-window").length'),0);
  await select('.account-row[data-provider="minimax"] .account-source','codex');
  assert.deepEqual(await ids(),[week,five,other]);
  await save();
  assert.deepEqual((await newest()).pages[3].items[0].windowRules,configured);

  await click('#add-page');
  await click('#add-account');
  assert.deepEqual(await ids(),[five,week,other]);
  for (const id of [five,week,other]) await click(line(id)+' .window-visible');
  await save();
  const final = await newest();
  assert.ok(final.pages.at(-1).items.at(-1).windowRules.every(rule => rule.visible === false));
  assert.deepEqual(final.pages[3].items[0].windowRules,configured);
  assert.equal(await evaluate(q(account+' .window-count')+'.textContent'),'0 / 3 已选');
  await click(line(other)+' .window-visible');
  await until(q(account+' .window-count')+'.textContent==="1 / 3 已选"');
});
