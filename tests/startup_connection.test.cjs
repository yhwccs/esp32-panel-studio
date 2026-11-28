const {test} = require('node:test');
const assert = require('node:assert/strict');
const {once} = require('node:events');
const {readFile} = require('node:fs/promises');
const {createServer} = require('node:http');
const path = require('node:path');
const {setTimeout: wait} = require('node:timers/promises');
const {editorAsset, openEditor, chromeAvailable} = require('./editor_browser.cjs');

test('startup follows Windows and choosing preview stops first-run USB discovery', {
  timeout:30000, skip:!chromeAvailable && 'Chromium required'
}, async t => {
  const data = {layout:{pages:[{name:'CPU',type:'metrics',background:'#10181d',cards:[]}]},
    metrics:{},accounts:{},ports:[],connection:{mode:'preview',port:'',host:''},autoDiscoverUsb:true,
    status:{connected:false,message:'等待 USB 小屏'}};
  let startup = {available:true,enabled:false,blockedByWindows:false,message:''};
  let rejectWrite = false;
  const writes = [];
  const server = createServer(async (req,res) => {
    const json = (body, code=200) => {res.writeHead(code,{'Content-Type':'application/json'});res.end(JSON.stringify(body));};
    if (req.url==='/api/state') return json(data);
    if (req.url==='/api/weather-config') return json({mode:'manual',location:null});
    if (req.url==='/api/startup' || req.url==='/api/connection') {
      if (req.method==='GET' && req.url==='/api/startup') return json(startup);
      assert.equal(req.method,'POST');
      assert.equal(req.headers['x-panel-client'],'editor');
      let raw = '';
      for await (const chunk of req) raw += chunk;
      const body = JSON.parse(raw);
      writes.push([req.url,body]);
      if (req.url==='/api/connection') {
        data.connection = body; data.autoDiscoverUsb = false;
        return json({ok:true});
      }
      if (rejectWrite) return json({error:'Windows 拒绝保存启动项。'},409);
      startup.enabled = body.enabled;
      return json(startup);
    }
    if (req.url.startsWith('/api/preview?')) {
      res.writeHead(200,{'Content-Type':'image/svg+xml'});
      return res.end('<svg xmlns="http://www.w3.org/2000/svg" width="368" height="448"/>');
    }
    const asset = editorAsset(req.url);
    if (!asset) return json({},404);
    res.writeHead(200,{'Content-Type':asset[1]+';charset=utf-8'});
    res.end(await readFile(path.join(__dirname,'../desktop/static',asset[0])));
  });
  server.listen(0,'127.0.0.1'); await once(server,'listening');
  t.after(()=>{server.closeAllConnections();server.close();});
  const {evaluate,call} = await openEditor(t,'http://127.0.0.1:'+server.address().port);
  async function until(expression) {
    for(let i=0;i<120;i++){ if(await evaluate(expression))return; await wait(25); }
    assert.fail(expression);
  }
  const click = id=>evaluate(`document.getElementById('${id}').click()`);
  await click('tab-connection');
  await until('!document.querySelector("#login-startup").disabled');
  assert.equal(await evaluate('document.querySelector("#data-mode").value'),'discover');
  assert.equal(await evaluate('document.querySelector("#board-state").textContent'),'正在查找 USB 小屏');
  assert.equal(await evaluate('document.querySelector("#save-connection").disabled'),true);
  await click('login-startup');
  await until('document.querySelector("#login-startup").checked && !document.querySelector("#login-startup").disabled');
  assert.deepEqual(writes,[['/api/startup',{enabled:true}]]);
  rejectWrite = true;
  await click('login-startup');
  await until('document.querySelector("#startup-status").textContent.includes("拒绝")');
  assert.equal(await evaluate('document.querySelector("#login-startup").checked'),true);
  rejectWrite = false;
  await click('login-startup');
  await until('!document.querySelector("#login-startup").checked && !document.querySelector("#login-startup").disabled');
  assert.equal(startup.enabled,false);
  startup = {available:true,enabled:false,blockedByWindows:true,message:'请在 Windows 设置中允许启动。'};
  await click('tab-layout'); await click('tab-connection');
  await until('document.querySelector("#startup-status").textContent.includes("允许启动")');
  assert.equal(await evaluate('document.querySelector("#login-startup").disabled'),true);
  await evaluate('const modesControl=document.querySelector("#data-mode");modesControl.value="preview";modesControl.dispatchEvent(new Event("change"));');
  await click('save-connection');
  await until('document.querySelector("#board-state").textContent==="仅在电脑预览"');
  assert.deepEqual(writes.at(-1),['/api/connection',{mode:'preview',port:'',host:''}]);
  assert.equal(await evaluate('document.querySelector("#data-mode option[value=discover]")===null'),true);
  data.connection = {mode:'usb',port:'COM9',host:''};
  await call('Runtime.evaluate',{expression:'poll()',awaitPromise:true});
  await until('document.querySelector("#transport-status").textContent.includes("COM9")');
  assert.ok(await evaluate('document.querySelector("#transport-status").textContent.includes("正在重试")'));
});
