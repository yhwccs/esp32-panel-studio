// Run with Node 22+ and Chrome, or set CHROME_PATH to a Chromium executable.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFile } = require('node:fs/promises');
const { createServer } = require('node:http');
const { once } = require('node:events');
const path = require('node:path');
const { setTimeout: wait } = require('node:timers/promises');
const {editorAsset, openEditor, chromeAvailable} = require('./editor_browser.cjs');
const staticDir = path.join(__dirname, '..', 'desktop', 'static');
const layout = {pages:['CPU','RAM','Disk'].map(name => ({
  name, type:'metrics', background:'#10181d', cards:[{metric:'cpu',label:name,color:'#888888'}]
}))};

test('watch preview drawer and animated page navigation', {
  timeout: 60000, skip: !chromeAvailable && 'Set CHROME_PATH to run the Chromium test'
}, async t => {
  let slowPage = -1, failedPage = -1;
  const server = createServer(async (req, res) => {
    if (req.url === '/api/state') {
      res.setHeader('Content-Type', 'application/json');
      return res.end(JSON.stringify({layout, metrics:{}, accounts:{}, status:{}, ports:[], connection:{mode:'preview',host:'',port:''}}));
    }
    if (req.url.startsWith('/api/preview?')) {
      const page = Number(new URL(req.url, 'http://localhost').searchParams.get('page'));
      if (page === slowPage) await wait(700);
      if (page === failedPage) { res.writeHead(503); return res.end(); }
      res.setHeader('Content-Type', 'image/svg+xml');
      return res.end('<svg xmlns="http://www.w3.org/2000/svg" width="' + (368+page) + '" height="448"/>');
    }
    const asset = editorAsset(req.url);
    if (!asset) { res.writeHead(404); return res.end(); }
    const [file, type] = asset;
    res.setHeader('Content-Type', type + ';charset=utf-8');
    res.end(await readFile(path.join(staticDir, file)));
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  t.after(() => { server.closeAllConnections(); server.close(); });

  const {call, evaluate} = await openEditor(t, 'http://127.0.0.1:' + server.address().port);
  await evaluate('document.querySelector("#screen").scrollIntoView({block:"center"})');
  const rect = await evaluate('document.querySelector("#screen").getBoundingClientRect().toJSON()');
  const logicalHeight = rect.width > rect.height ? 368 : 448;
  async function stroke(start, trace, expectOpen) {
    const epoch = Date.now()/1000 - .4;
    async function pointer(type, ms, delta) {
      await call('Input.dispatchMouseEvent', {
        type, timestamp:epoch + ms/1000, x:rect.x + rect.width/2,
        y:rect.y + rect.height*(start + delta)/logicalHeight, clickCount:1,
        button:type === 'mouseMoved' ? 'none' : 'left', buttons:type === 'mouseReleased' ? 0 : 1
      });
    }
    await pointer('mousePressed', 0, 0);
    for (const [i, sample] of trace.entries()) {
      await pointer(i === trace.length-1 ? 'mouseReleased' : 'mouseMoved', ...sample);
    }
    assert.equal(await evaluate('!document.querySelector("#watch-drawer").inert'), expectOpen, JSON.stringify(trace));
    await wait(245);
  }
  await stroke(12, [[35,10]], true);
  await stroke(280, [[23,-12]], false);
  await stroke(12, [[14,9],[26,14]], true);
  await stroke(280, [[12,-8],[25,-13]], false);
  await stroke(12, [[15,12],[148,12]], false);
  await stroke(12, [[135,12]], false);
  await stroke(12, [[15,19],[30,11]], false);
  await stroke(12, [[75,4],[95,15]], true);
  await stroke(280, [[75,-4],[95,-15]], false);

  async function until(expression, timeout = 3000) {
    const limit = Date.now() + timeout;
    while (Date.now() < limit) {
      if (await evaluate(expression)) return;
      await wait(30);
    }
    assert.fail('Timed out waiting for ' + expression);
  }
  const stableImage = page => 'document.querySelector("#preview-image > img")?.naturalWidth === ' + (368+page);
  async function horizontal(type, delta, ms, epoch) {
    await call('Input.dispatchMouseEvent', {
      type, timestamp:epoch+ms/1000, x:rect.x + rect.width*(.9+delta), y:rect.y+rect.height*.5,
      clickCount:1, button:type === 'mouseMoved' ? 'none' : 'left', buttons:type === 'mouseReleased' ? 0 : 1
    });
  }
  let epoch = Date.now()/1000-1;
  await horizontal('mousePressed', 0, 0, epoch);
  await horizontal('mouseMoved', -.72, 80, epoch);
  await until('document.querySelectorAll(".page-track img").length === 2');
  const fraction = await evaluate('new DOMMatrix(getComputedStyle(document.querySelector(".page-track")).transform).m41 / document.querySelector("#screen").clientWidth');
  assert.ok(Math.abs(fraction + .72) < .02, 'two frozen frames follow the pointer');
  await horizontal('mouseMoved', -.59, 140, epoch);
  await horizontal('mouseReleased', -.59, 300, epoch);
  await until(stableImage(0)); // Deliberate reversal cancels even beyond halfway.

  epoch = Date.now()/1000-1;
  await horizontal('mousePressed', 0, 0, epoch);
  await horizontal('mouseReleased', -.1, 60, epoch);
  await until(stableImage(1)); // A short fast release commits.
  await evaluate('document.querySelector("#next-page").click()');
  await until(stableImage(2));
  await evaluate('document.querySelector("#screen").focus()');
  async function key(name) {
    await call('Input.dispatchKeyEvent', {type:'keyDown', key:name, code:name});
    await call('Input.dispatchKeyEvent', {type:'keyUp', key:name, code:name});
  }
  await key('ArrowRight');
  assert.equal(await evaluate('document.querySelector(".page-sheet:last-child")?.style.left'), '100%');
  await until(stableImage(0)); // Forward wrap.
  await key('ArrowLeft');
  await until(stableImage(2));
  slowPage = 0;
  await evaluate('document.querySelectorAll(".page-tab")[0].click()');
  await wait(270);
  assert.equal(await evaluate('document.querySelector(".page-sheet:last-child").textContent'), '正在加载第 1 页');
  await evaluate('document.querySelectorAll(".page-tab")[1].click()');
  await until(stableImage(1));
  await wait(750);
  await until(stableImage(1)); // Late response cannot replace a newer selection.
  slowPage = -1;
  failedPage = 2;
  await evaluate('document.querySelector("#next-page").click()');
  await until('!document.querySelector(".page-track") && document.querySelector("#preview-state").textContent === "预览暂停"');
  assert.equal(await evaluate('!!document.querySelector("#preview-image img")'), false);
  failedPage = -1;
  await until(stableImage(2), 5000); // Next live refresh recovers the exact selected page.

  await evaluate('document.querySelector("#screen").focus()');
  await key('ArrowDown');
  assert.equal(await evaluate('document.querySelector("#watch-title").textContent'), '设置');
  assert.equal(await evaluate('document.querySelector("#watch-drawer").getAttribute("aria-labelledby")'), 'watch-title');
  assert.equal(await evaluate('document.querySelector("#display-heading").textContent'), '小屏显示设置');
  assert.equal(await evaluate('document.querySelector("#watch-done")'), null);
  assert.equal(await evaluate('document.querySelectorAll("#watch-drawer [data-setting=interval] input[type=range]").length'), 1);
  async function railsMatchDevice(width, brightnessY, intervalY) {
    const centers = await evaluate(`{
      const screen = document.getElementById("screen").getBoundingClientRect();
      const unit = screen.width / ${width};
      ["watch-brightness","watch-interval"].map(id => {
        const r = document.getElementById(id).getBoundingClientRect();
        return [(r.left-screen.left)/unit+8,(r.right-screen.left)/unit-8,(r.top+r.height/2-screen.top)/unit];
      })
    }`);
    for (const [idx, y] of [brightnessY,intervalY].entries()) {
      for (const [col, expected] of [32,width-32,y].entries()) {
        assert.ok(Math.abs(centers[idx][col]-expected)<=1, `unexpected slider geometry ${centers[idx]}`);
      }
    }
  }
  await wait(210);
  await call('Runtime.evaluate',{expression:'document.fonts.ready',awaitPromise:true});
  const fontCases = ['#watch-title', '.watch-theme button', '#watch-level',
    '#watch-interval-value', '[data-setting=rotation] button', '#watch-network'];
  await call('DOM.enable',{});
  await call('CSS.enable',{});
  const {root} = await call('DOM.getDocument',{});
  for (const selector of fontCases) {
    const {nodeId} = await call('DOM.querySelector',{nodeId:root.nodeId,selector});
    const {fonts} = await call('CSS.getPlatformFontsForNode',{nodeId});
    assert.ok(fonts.length && fonts.every(font => font.isCustomFont && font.glyphCount>0
      && font.familyName.startsWith('Noto Sans SC')), selector+' rendered with '+JSON.stringify(fonts));
  }
  await railsMatchDevice(368,147,247);
  await evaluate('document.querySelector("#watch-brightness").focus()');
  await key('ArrowLeft');
  assert.equal(await evaluate('document.querySelector("#watch-level").value'), '99%');
  assert.equal(await evaluate('document.querySelector("#screen").style.filter'), 'brightness(99%)');
  await evaluate('document.querySelector("[data-setting=rotation] [data-value=\'90\']").click()');
  assert.equal(await evaluate('document.querySelector("#preview-resolution").textContent'), '448 × 368 px');
  await railsMatchDevice(448,126,195);
  assert.equal(await evaluate('document.querySelector("#watch-battery").textContent'), '--%');
  assert.match(await evaluate('document.querySelector("#watch-clock").textContent'), /^\d\d:\d\d$/);
  await evaluate('document.querySelector("#watch-interval").focus()');
  for (let i=0;i<2;i++) await key('ArrowRight');
  assert.equal(await evaluate('document.querySelector("#watch-interval-value").value'), '2 秒');
  await key('Escape');
  await until('!!document.querySelector(".page-track")', 6500);
  await until(stableImage(0));
});
