const {test} = require('node:test');
const assert = require('node:assert/strict');
const {execFileSync} = require('node:child_process');
const {createServer} = require('node:http');
const {once} = require('node:events');
const {existsSync} = require('node:fs');
const {mkdir, readFile, writeFile} = require('node:fs/promises');
const {setTimeout: wait} = require('node:timers/promises');
const path = require('node:path');
const {editorAsset, openEditor, chromeAvailable} = require('./editor_browser.cjs');

const root = path.join(__dirname, '..');
const pages = [
  {type:'metrics', name:'电脑性能监控与内存使用情况', background:'#10181d', cards:[
    {metric:'cpu', label:'CPU 使用率', color:'#66ca9a'},
    {metric:'ram', label:'系统物理内存与工作集使用情况', color:'#75b6fb'}]},
  {type:'accounts', name:'多账号额度与重置时间', background:'#10181d', providers:['codex','claude']},
  ...['本地天气', '长期趋势与峰值', '夜间显示', '存储与传输', '今日概览', '外出使用'].map(
    name => ({type:'weather', name, background:'#10181d'}))
];
const metrics = {
  cpu:{label:'CPU 使用率', value:'37%', percent:37, detail:'12 核心'},
  ram:{label:'内存使用率', value:'62%', percent:62, detail:'19.8 / 32 GB'}
};
const accounts = {codex:{label:'ChatGPT / Codex', plan:'Pro', windows:[
  {id:'week', label:'团队工作区的每周总额度与下一次重置时间', percent:62}]},
  claude:{label:'Claude Code', plan:'Pro', windows:[]}};

function fixturePreviews() {
  const venv = path.join(root, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
  const python = process.env.PANEL_TEST_PYTHON || (existsSync(venv) ? venv : 'python');
  const script = [
    'import base64, io, json, sys', 'from datetime import datetime', 'from desktop.display import render',
    'pages, metrics, accounts = json.load(sys.stdin.buffer)', 'images = []',
    'for i in range(len(pages)):',
    '    image = render({"pages":pages}, metrics, datetime(2026,11,28,9,30), page=i, accounts=accounts)',
    '    buf=io.BytesIO()', '    image.save(buf, "PNG")',
    '    images.append(base64.b64encode(buf.getvalue()).decode("ascii"))', 'print(json.dumps(images))'
  ].join('\n');
  return JSON.parse(execFileSync(python, ['-c',script], {cwd:root, input:JSON.stringify([pages,metrics,accounts])}))
    .map(data => Buffer.from(data, 'base64'));
}

test('long page names, card actions and device radios stay usable at desktop, zoomed and phone sizes', {
  timeout:45000, skip:!chromeAvailable && 'Set CHROME_PATH to run the Chromium test'
}, async t => {
  const images = fixturePreviews();
  const devices = ['cafe00000011','cafe00000022','cafe00000033'].map((id,i) => ({
    id, port:'COM' + (41+i), host:'192.168.100.' + (200+i), usbPresent:i===0,
    connected:i<2, mode:i===0 ? 'usb' : 'wifi'
  }));
  const data = {layout:{pages}, metrics, accounts, devices, ports:[], selectedDeviceId:devices[0].id, controlEpoch:7,
    generation:6, autoDiscoverUsb:true, connection:{mode:'usb', port:devices[0].port, host:devices[0].host},
    status:{connected:true, connectionState:'connected', paged:true, lastAckAt:0, lastProbeAt:0,
      display:{current:true,surface:'data',view:'data',paints:4,intervalSlider:true},
      settings:{brightness:75, interval:0, page:0, rotation:0, theme:'dark', mouseSpeed:4, scrollReversed:true}}};
  const changes = [];
  const server = createServer(async (req,res) => {
    const u = new URL(req.url, 'http://localhost');
    const send = (body, mime='application/json', status=200) => {
      res.writeHead(status, {'Content-Type':mime});
      res.end(body);
    };
    if (u.pathname === '/api/state') {
      data.status.lastProbeAt = Date.now()/1000;
      return send(JSON.stringify(data));
    }
    if (u.pathname === '/api/startup') return send('{"available":true,"enabled":false}');
    if (u.pathname === '/api/weather-config') return send('{"mode":"manual","location":null}');
    if (u.pathname === '/api/wifi-scan') return send(JSON.stringify({
      networks:[{ssid:'办公室 2.4G',rssi:-52,secure:true},{ssid:'访客网络',rssi:-74,secure:true}]
    }));
    if (u.pathname === '/api/preview') return send(images[Number(u.searchParams.get('page'))], 'image/png');
    if (u.pathname === '/api/active-device') {
      let raw = '';
      for await (const chunk of req) raw += chunk;
      const body = JSON.parse(raw);
      changes.push(body);
      const device = devices.find(d => d.id === body.id);
      data.selectedDeviceId = device.id;
      data.connection = {mode:device.mode, port:device.port, host:device.host};
      data.controlEpoch++;
      return send('{"ok":true}');
    }
    const asset = editorAsset(u.pathname);
    if (!asset) return send('{}', 'application/json', 404);
    send(await readFile(path.join(root, 'desktop/static', asset[0])), asset[1]+';charset=utf-8');
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  t.after(() => {server.closeAllConnections(); server.close();});
  const {call, evaluate} = await openEditor(t, 'http://127.0.0.1:'+server.address().port);
  const query = selector => 'document.querySelector(' + JSON.stringify(selector) + ')';
  const click = selector => evaluate(query(selector)+'.click()');
  const focus = selector => evaluate(query(selector)+'.focus()');
  async function until(expression) {
    for (let n=0; n<120; n++) {
      if (await evaluate(expression)) return;
      await wait(30);
    }
    assert.fail(expression);
  }
  async function press(key, code) {
    for (const type of ['keyDown','keyUp']) {
      const text = type === 'keyDown' && key === 'Enter' ? '\r' : undefined;
      await call('Input.dispatchKeyEvent',{type, key, code:key, windowsVirtualKeyCode:code, text});
    }
  }
  async function shot(name) {
    if (!process.env.PANEL_UI_SCREENSHOTS) return;
    const folder = path.resolve(process.env.PANEL_UI_SCREENSHOTS);
    await mkdir(folder,{recursive:true});
    const {data:png} = await call('Page.captureScreenshot',{format:'png'});
    await writeFile(path.join(folder,name+'.png'),Buffer.from(png,'base64'));
  }
  async function pageFits(label) {
    const overflow = await evaluate(`document.documentElement.scrollWidth <= innerWidth ? [] :
      [[document.documentElement.scrollWidth, innerWidth], ...[...document.querySelectorAll('body *')].filter(e => {
        const b=e.getBoundingClientRect();return b.width && (b.left < -1 || b.right > innerWidth+1);
      }).slice(0,8).map(e=>[e.id || e.tagName,Math.round(e.getBoundingClientRect().right)])]`);
    assert.deepEqual(overflow,[],label);
  }
  for (const [name, width, height, scale] of [
    ['desktop',1440,900,1], ['laptop',1280,720,1], ['target125',1266,883,1.25],
    ['zoom125',1092,614,1.25], ['phone',375,812,1]
  ]) {
    await call('Emulation.setDeviceMetricsOverride',{width,height,deviceScaleFactor:scale,mobile:false});
    await click('#tab-layout');
    await until('!document.querySelector("#layout-view").hidden');
    await evaluate('scrollTo(0,0)');
    await pageFits(name+' layout overflow');
    const geometry = await evaluate(`["layout-preview","layout-editor","layout-display"].map(id=>{
      const r=document.getElementById(id).getBoundingClientRect();return {x:r.x,y:r.y,right:r.right};
    })`);
    const [preview, editor, display] = geometry;
    if (['desktop','laptop','target125'].includes(name)) {
      assert.ok(preview.right <= editor.x && editor.right <= display.x
        && Math.max(preview.y,editor.y,display.y)-Math.min(preview.y,editor.y,display.y) <= 2,
        name+' shows the preview, editor and device settings side by side');
      assert.ok(await evaluate('document.querySelector("#display-form").getBoundingClientRect().bottom <= innerHeight'),
        name+' shows all device settings in the first viewport');
    } else if (name === 'zoom125') {
      assert.ok(preview.right<=editor.x && display.y>preview.y,'narrower desktop fits two columns');
    } else if (name === 'phone') {
      assert.ok(preview.y < editor.y && editor.y < display.y,'phone keeps the three panels in reading order');
    }
    assert.equal(await evaluate('document.querySelectorAll(".page-tab").length'),8);
    assert.ok(await evaluate(`["device-brightness","device-interval","device-rotation","device-theme",
      "device-mouse-speed","device-scroll-direction"].every(id => {
        const control=document.getElementById(id), rect=control.getBoundingClientRect();
        return control.closest("#layout-view") && control.checkVisibility() && !control.matches(":disabled")
          && rect.left >= 0 && rect.right <= document.documentElement.clientWidth+1;
      })`),name+' device controls are visible on the layout page');
    const labelsFit = await evaluate(`[...document.querySelectorAll('.layout-fields .field > span, .metric-row .field > span')]
      .every(e => {const text=document.createRange();text.selectNodeContents(e);return text.getClientRects().length===1;})`);
    assert.ok(labelsFit,name+' form labels wrapped');
    const hiddenTools = await evaluate(`[...document.querySelectorAll('.metric-row .card-menu')].every(e=>!e.open)
      && document.querySelectorAll('.metric-row .card-menu').length===2`);
    assert.ok(hiddenTools);
    await shot(name+'-layout');
    if (name === 'target125') {
      await focus('#screen');
      await press('ArrowDown',40);
      await until('!document.getElementById("watch-drawer").inert');
      await wait(210);
      await shot(name+'-drawer');
      await focus('#screen');
      await press('Escape',27);
    }
    if (name === 'phone') {
      await evaluate('document.querySelector(".editor-panel").scrollIntoView()');
      await shot('phone-page-editor');
    }
    if (name === 'phone') {
      await focus('#layout-jumps [data-layout-target="layout-display"]');
      await press('Enter',13);
      await until('document.activeElement.id === "display-heading"');
      assert.ok(await evaluate(`location.hash === "#layout" && document.activeElement.getBoundingClientRect().top >= 0
        && document.activeElement.getBoundingClientRect().bottom <= innerHeight`));
    } else if (name === 'zoom125') {
      await evaluate('document.querySelector("#display-heading").scrollIntoView({block:"start"})');
    }
    if (name === 'phone' || name === 'zoom125') {
      await shot(name+'-display-settings');
    }
    await evaluate('window.scrollTo(0, 300)');
    await click(name === 'phone' ? '#display-target' : '#tab-connection');
    await until('!document.querySelector("#connection-view").hidden');
    await until('window.scrollY === 0');
    await pageFits(name+' connection overflow');
    assert.equal(await evaluate('document.querySelector("#connection-view #display-form")'),null);
    const connectionFields = await evaluate(`["manual-target-heading","provision-heading","data-mode","save-connection",
      "provision-port","wifi-networks","wifi-password","scan-wifi"].map(id=>{
      const el=document.getElementById(id);
      return !!el && el.checkVisibility() && !el.closest("details:not([open])");
    })`);
    assert.deepEqual(connectionFields,Array(8).fill(true),name+' manual connection and USB provisioning are open on entry');
    const radios = await evaluate(`[...document.querySelectorAll('.device-choice')].map(row=>{
      const [radio, desc, state]=row.children;
      const box=radio.getBoundingClientRect(), info=desc.getBoundingClientRect(), status=state.getBoundingClientRect();
      const text=document.createRange();text.selectNodeContents(state);
      return box.width>=12 && box.width<=24 && Math.abs(box.width-box.height)<=2 &&
        info.width>=120 && text.getClientRects().length===1 && box.right<=info.left && info.right<=status.left+1;
    })`);
    assert.deepEqual(radios,[true,true,true],name+' device rows');
    await shot(name+'-devices');
    if (name === 'phone' || name === 'zoom125') {
      await evaluate('document.querySelector("#provision-heading").scrollIntoView({block:"start"}); scrollBy(0,-100)');
      await shot(name+'-usb-wifi');
    }
  }
  await focus('[name=control-device]:checked');
  await press('ArrowDown',40);
  await until('!state.routePending && document.activeElement.value==="cafe00000022"');
  assert.equal(changes.length,1);
  assert.equal(changes[0].deviceId,devices[0].id);
  assert.equal(changes[0].id,devices[1].id);
  await click('#tab-layout');
  await until('!document.querySelector("#layout-view").hidden');
  await until('document.querySelector("#display-target").textContent.includes("Wi-Fi")');
  assert.ok(await evaluate('document.querySelector("#display-target").textContent.includes("192.168.100.201")'));
  const menu = '.metric-row .card-menu';
  await focus(menu+' summary');
  assert.ok(await evaluate('document.activeElement.matches(".card-menu summary")'),'card action toggle received focus');
  await press('Enter',13);
  await until(query(menu)+'.open');
  await press('Tab',9);
  assert.match(await evaluate('document.activeElement.getAttribute("aria-label")'),/下移/);
  await press('Escape',27);
  assert.ok(await evaluate('document.activeElement.matches(".card-menu summary") && !document.activeElement.parentElement.open'));
  await press('Enter',13);
  await press('Tab',9);
  await press('Enter',13);
  assert.equal(await evaluate('state.layout.pages[0].cards[0].metric'),'ram');
  assert.ok(await evaluate('document.activeElement.matches(".metric-source")'));
  assert.equal(await evaluate('document.querySelector("#save-layout").disabled'),false);
  const accountTab = '.page-tab:nth-child(2)';
  await focus(accountTab);
  await press('Enter',13);
  await until('document.querySelectorAll(".account-row").length===2');
  assert.ok(await evaluate('document.activeElement.matches(".page-tab[aria-current=page]")'));
  await pageFits('long quota window overflow');
  await focus('.selection-mode .mode-button');
  await press('Enter',13);
  await until('document.querySelectorAll(".account-row").length===1');
  assert.ok(await evaluate('document.activeElement.matches(".mode-button[aria-pressed=true]")'));
});
