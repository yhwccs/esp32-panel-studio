const {test} = require('node:test');
const assert = require('node:assert/strict');
const {once} = require('node:events');
const {readFile} = require('node:fs/promises');
const {createServer} = require('node:http');
const path = require('node:path');
const {setTimeout: wait} = require('node:timers/promises');
const {editorAsset, openEditor, chromeAvailable} = require('./editor_browser.cjs');

async function until(check) {
  for (let i = 0; i < 100; i++) {
    if (await check()) return;
    await wait(30);
  }
  assert.fail('Timed out waiting for the display control');
}

test('device settings coalesce slider input, preserve reversals and stay bound to one board', {
  timeout: 40000, skip: !chromeAvailable && 'Set CHROME_PATH to run the Chromium test'
}, async t => {
  let layout = {pages:[{name:'CPU', type:'metrics', background:'#10181d',
    cards:[{metric:'cpu', label:'CPU', color:'#eeeeee'}]}]};
  let settings = {brightness:50, interval:10, rotation:0, page:0};
  let intervalSlider = false;
  let connection = {mode:'usb', port:'COM41', host:''}, offline = false;
  const writes = [], savedLayouts = [];
  const server = createServer(async (req, res) => {
    function json(payload, status = 200) {
      res.writeHead(status, {'Content-Type':'application/json'});
      res.end(JSON.stringify(payload));
    }
    if (req.url === '/api/state') {
      if (offline) return json({error:'连接中断'}, 503);
      return json({layout, metrics:{}, accounts:{}, status:{connected:true, paged:true, settings,display:{intervalSlider}},
        connection, ports:[]});
    }
    if (req.url === '/api/display-settings') {
      let data = '';
      for await (const part of req) data += part;
      const body = JSON.parse(data);
      writes.push({body, finish(ok = true) {
        if (!ok) return json({error:'小屏未响应'}, 503);
        settings = {...settings, ...body.changes};
        json({ok:true, settings});
      }});
      return;
    }
    if (req.url === '/api/layout') {
      let data = '';
      for await (const part of req) data += part;
      layout = JSON.parse(data);
      savedLayouts.push(layout);
      return json({ok:true});
    }
    if (req.url.startsWith('/api/preview?')) {
      res.writeHead(200, {'Content-Type':'image/svg+xml'});
      return res.end('<svg xmlns="http://www.w3.org/2000/svg" width="368" height="448"/>');
    }
    const file = editorAsset(req.url);
    if (!file) return json({}, 404);
    res.writeHead(200, {'Content-Type':file[1] + ';charset=utf-8'});
    res.end(await readFile(path.join(__dirname, '..', 'desktop', 'static', file[0])));
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  t.after(() => {server.closeAllConnections(); server.close();});
  const {evaluate} = await openEditor(t, 'http://127.0.0.1:' + server.address().port);
  await evaluate(`location.hash = '#layout';
    window.adjust = (key, value, event = 'change') => {
      const control = document.getElementById(key==='interval' && document.getElementById('device-interval').disabled ? 'device-interval-legacy' : 'device-' + key);
      control.value = value;
      control.dispatchEvent(new Event(event, {bubbles:true}));
    }`);
  const hint = () => evaluate('document.getElementById("display-sync").textContent');
  const read = key => evaluate('document.getElementById("device-' + key + '").value');
  assert.equal(await evaluate('document.querySelectorAll("#layout-view #display-form").length'), 1);
  assert.ok(await evaluate('document.getElementById("device-brightness").checkVisibility()'));
  await evaluate(`{const name = document.getElementById("page-name");
    name.value = "性能监控草稿"; name.dispatchEvent(new Event("input",{bubbles:true}));}`);
  assert.equal(await evaluate('document.getElementById("save-layout").disabled'), false);
  assert.equal(await read('brightness'), '50');
  assert.equal(await evaluate('document.querySelector("#display-form button[type=submit]")'), null);

  await evaluate("[62,75,83].forEach(n => adjust('brightness', n, 'input'))");
  await until(() => writes.length === 1);
  assert.deepEqual(writes[0].body, {target:{mode:'usb', port:'COM41'}, changes:{brightness:83}});
  assert.equal(await evaluate('document.getElementById("display-fields").disabled'), false);
  await evaluate("adjust('brightness',50); adjust('interval',0); adjust('rotation',90)");
  assert.equal(await read('brightness'), '50');
  assert.match(await hint(), /正在保存/);
  assert.equal(writes.length, 1);
  writes[0].finish();
  await until(() => writes.length === 2);
  assert.deepEqual(writes[1].body.changes, {brightness:50, interval:0, rotation:90});
  writes[1].finish();
  await until(async () => (await hint()).includes('已保存'));
  assert.equal(savedLayouts.length,0,'automatic device settings cannot submit a layout draft');
  assert.equal(await evaluate('document.getElementById("page-name").value'), '性能监控草稿');
  assert.equal(await evaluate('document.getElementById("save-layout").disabled'), false);
  await evaluate('document.getElementById("save-layout").click()');
  await until(async () => savedLayouts.length === 1 && await evaluate('document.getElementById("save-layout").disabled'));
  assert.equal(savedLayouts[0].pages[0].name,'性能监控草稿');
  assert.deepEqual(Object.keys(savedLayouts[0]),['pages']);
  assert.equal(writes.length,2,'saving the layout must not reapply device settings');

  await evaluate("adjust('brightness',67,'input'); adjust('brightness',50,'input')");
  await wait(270);
  assert.equal(writes.length, 2, 'returning before the slider timer should require no write');
  await evaluate("adjust('rotation',180)");
  await until(() => writes.length === 3);
  writes[2].finish(false);
  await until(async () => (await hint()).includes('保存失败'));
  assert.equal(await read('rotation'), '180');
  await evaluate("adjust('rotation',270)");
  await until(() => writes.length === 4);
  assert.deepEqual(writes[3].body.changes, {rotation:270});
  writes[3].finish();
  await until(async () => (await hint()).includes('已保存'));

  connection = {...connection, port:'COM42'};
  settings = {brightness:64, interval:20, rotation:0, page:0};
  await evaluate("adjust('brightness',99,'input'); void poll()");
  await until(async () => await read('brightness') === '64');
  await wait(250);
  assert.equal(writes.length, 4, 'a queued slider value cannot carry over to another board');
  await evaluate("adjust('interval',5)");
  await until(() => writes.length === 5);
  assert.deepEqual(writes[4].body, {target:{mode:'usb', port:'COM42'}, changes:{interval:5}});
  await evaluate("adjust('rotation',180)");
  offline = true;
  await evaluate('void poll()');
  await until(async () => (await hint()).includes('等待电脑服务'));
  assert.ok(await evaluate('document.querySelector("#layout-view #display-form").checkVisibility()'));
  assert.ok(await evaluate('document.getElementById("device-brightness").matches(":disabled")'));
  writes[4].finish();
  await wait(50);
  offline = false;
  connection = {mode:'wifi', host:'192.168.1.2', port:''};
  settings = {brightness:45, interval:30, rotation:90, page:0};
  await evaluate('void poll()');
  await until(async () => await read('interval') === '30');
  assert.equal(await read('rotation'), '90');
  assert.equal(writes.length, 5, 'queued edits should be cleared on disconnect');
  assert.equal(await evaluate('document.getElementById("mouse-speed-field").hidden'), true);
  settings.mouseSpeed = 3;
  await evaluate('void poll()');
  await until(async () => (await read('mouse-speed')) === '3');
  await evaluate("adjust('mouse-speed',5)");
  await until(() => writes.length === 6);
  assert.deepEqual(writes[5].body.changes,{mouseSpeed:5});
  writes[5].finish();
  await until(async () => (await hint()).includes('已保存'));
  assert.equal(await evaluate('document.getElementById("interval-slider-field").hidden'),true);
  intervalSlider=true;
  await evaluate('void poll()');
  await until(async()=> !(await evaluate('document.getElementById("interval-slider-field").hidden')));
  await evaluate("adjust('interval',17,'input');adjust('interval',43,'input');adjust('interval',43)");
  await until(()=>writes.length===7);
  assert.deepEqual(writes[6].body.changes,{interval:43});
  assert.equal(await evaluate('document.getElementById("interval-value").value'),'43 秒');
  writes[6].finish();
  await until(async () => (await hint()).includes('已保存'));
  await evaluate("adjust('interval',0)");
  await until(()=>writes.length===8);
  assert.equal(await evaluate('document.getElementById("interval-value").value'),'关闭');
  writes[7].finish();
  await until(async () => (await hint()).includes('已保存'));

  const directionHidden = () => evaluate('document.getElementById("scroll-direction-field").hidden');
  const directionDisabled = () => evaluate('document.getElementById("device-scroll-direction").disabled');
  assert.equal(await directionHidden(), true);
  assert.equal(await directionDisabled(), true);
  await evaluate("adjust('scroll-direction','true')");
  assert.equal(writes.length, 8);
  settings.scrollReversed = true;
  await evaluate('void poll()');
  await until(async () => (await read('scroll-direction')) === 'true');
  assert.equal(await directionHidden(), false);
  assert.equal(await directionDisabled(), false);
  assert.equal(await evaluate('document.getElementById("device-scroll-direction").selectedOptions[0].textContent'), '上滑查看下方内容（默认）');
  await evaluate("adjust('scroll-direction','false')");
  await until(() => writes.length === 9);
  assert.deepEqual(writes[8].body, {target:{mode:'wifi',host:'192.168.1.2'},changes:{scrollReversed:false}});
  await evaluate('void poll()');
  assert.equal(await read('scroll-direction'), 'false');
  writes[8].finish();
  await until(async () => (await hint()).includes('已保存'));
  assert.equal(settings.scrollReversed,false);
  assert.equal(await evaluate('document.getElementById("device-scroll-direction").selectedOptions[0].textContent'), '上滑查看上方内容');
  await evaluate("adjust('scroll-direction','true')");
  await until(() => writes.length === 10);
  assert.deepEqual(writes[9].body.changes, {scrollReversed:true});
  writes[9].finish();
  await until(async () => (await hint()).includes('已保存'));
  connection = {mode:'usb',port:'COM44',host:''};
  settings = {brightness:65, interval:5, rotation:0, page:0, mouseSpeed:3};
  await evaluate('void poll()');
  await until(directionHidden);
  assert.equal(await directionDisabled(), true);
  assert.equal(await read('scroll-direction'), '');
  assert.equal(writes.length, 10);
});
