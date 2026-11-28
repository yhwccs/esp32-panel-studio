const {test} = require('node:test');
const assert = require('node:assert/strict');
const {once} = require('node:events');
const {readFile} = require('node:fs/promises');
const {createServer} = require('node:http');
const path = require('node:path');
const {setTimeout: wait} = require('node:timers/promises');
const {editorAsset, openEditor, chromeAvailable} = require('./editor_browser.cjs');

test('board status follows real acknowledgements, presentation proofs and saved connection targets', {
  timeout: 30000, skip: !chromeAvailable && 'Set CHROME_PATH to run the Chromium test'
}, async t => {
  const sec = () => Date.now()/1000;
  const data = {
    layout:{pages:[{type:'metrics',name:'CPU',background:'#10181d',cards:[{metric:'cpu',label:'CPU',color:'#999999'}]}]},
    metrics:{}, accounts:{}, ports:[], connection:{mode:'usb',port:'COM41',host:''},
    status:{connected:true,paged:true,settings:{page:0,interval:0,brightness:55,rotation:0},deviceIp:'192.168.4.28',
      lastAckAt:sec()-301,lastPaintAt:sec()-301,lastProbeAt:sec(),staleAfterSeconds:15,
      display:{surface:'data',view:'data',current:true,page:0,paints:3,receivedFrames:64,frame:58,generation:333}}
  };
  let failState=false, holdState=null;
  const saves=[];
  const server=createServer(async(req,res)=>{
    if(req.url==='/api/state'){
      if(holdState)await holdState;
      res.writeHead(failState?503:200,{'Content-Type':'application/json'});return res.end(JSON.stringify(failState?{}:data));
    }
    if(req.url==='/api/connection'){
      let body='';for await(const chunk of req)body+=chunk;
      data.connection=JSON.parse(body);saves.push(data.connection);
      data.status={connected:false,message:'正在连接小屏',paged:false,settings:null};
      res.writeHead(200,{'Content-Type':'application/json'});return res.end('{"ok":true}');
    }
    if(req.url.startsWith('/api/preview?')){
      res.writeHead(200,{'Content-Type':'image/svg+xml'});return res.end('<svg xmlns="http://www.w3.org/2000/svg" width="368" height="448"/>');
    }
    const asset=editorAsset(req.url);
    if(!asset){res.writeHead(404);return res.end();}
    const [file,mime]=asset;res.writeHead(200,{'Content-Type':mime+';charset=utf-8'});
    res.end(await readFile(path.join(__dirname,'../desktop/static',file)));
  });
  server.listen(0,'127.0.0.1');await once(server,'listening');
  t.after(()=>{server.closeAllConnections();server.close();});
  const {call,evaluate}=await openEditor(t,'http://127.0.0.1:'+server.address().port);
  const poll=()=>call('Runtime.evaluate',{expression:'poll()',awaitPromise:true});
  const text=id=>evaluate('document.getElementById('+JSON.stringify(id)+').textContent');
  const getHost=()=>evaluate('document.getElementById("data-host").value');
  const field=(id,value,event)=>evaluate(`{const e=document.getElementById(${JSON.stringify(id)});e.value=${JSON.stringify(value)};e.dispatchEvent(new Event(${JSON.stringify(event)}));}`);
  async function until(read,value){
    for(let i=0;i<120;i++){if(await read()===value)return;await wait(30);}
    assert.equal(await read(),value);
  }

  // A static page keeps its confirmed visual state with fresh device probes.
  assert.equal(await text('board-state'),'小屏画面已确认');
  assert.ok((await text('board-last-paint')).includes('5 分钟前'));
  assert.ok((await text('transport-status')).includes('USB 串口 · COM41'));
  assert.equal(await text('service-text'),'电脑服务在线');
  data.status.display.current=false;await poll();
  assert.equal(await text('board-state'),'新画面待显示');
  data.status.display.surface='settings';await poll();
  assert.equal(await text('board-state'),'小屏正显示设置页');
  data.status.display.surface='data';data.status.display.current=true;
  data.status.lastProbeAt=sec()-40;data.status.lastAckAt=sec();await poll();
  assert.equal(await text('board-state'),'已收帧 · 屏幕待确认');
  data.status.lastProbeAt=sec();data.status.staleAfterSeconds=0.3;await poll();
  await until(()=>text('board-state'),'小屏确认已超时');
  assert.equal(await evaluate('document.querySelector("#board-dot").classList.contains("live")'),false);
  assert.equal(await text('service-text'),'电脑服务在线');
  assert.notEqual(await text('sample-time'),'—');
  data.status.staleAfterSeconds=15;data.status.lastProbeAt=sec();
  const oldDisplay=data.status.display;
  data.status.display=null;data.status.lastAckAt=sec();await poll();
  assert.equal(await text('board-state'),'已收帧 · 屏幕待确认');
  data.status.display=oldDisplay;
  failState=true;await poll();
  assert.equal(await text('board-state'),'无法读取小屏状态');
  assert.equal(await text('service-text'),'电脑服务离线');
  failState=false;await poll();

  await evaluate('document.querySelector("#tab-connection").click()');
  await field('data-mode','wifi','change');
  assert.equal(await getHost(),'192.168.4.28');
  assert.equal(saves.length,0);
  assert.ok((await text('transport-status')).includes('COM41'));
  await field('data-host','192.168.4.99','input');await poll();
  await field('data-mode','usb','change');await field('data-mode','wifi','change');
  assert.equal(await getHost(),'192.168.4.99');
  await field('data-host','','input');await field('data-mode','usb','change');
  data.status.deviceIp='345.255.255.255';await poll();await field('data-mode','wifi','change');
  assert.equal(await getHost(),'');
  await field('data-mode','usb','change');
  data.status.deviceIp='192.168.4.28';data.status.lastProbeAt=sec()-80;data.status.lastAckAt=sec()-80;await poll();
  await field('data-mode','wifi','change');assert.equal(await getHost(),'');
  await field('data-mode','usb','change');data.status.lastProbeAt=sec();await poll();
  await field('data-mode','wifi','change');assert.equal(await getHost(),'192.168.4.28');

  let release;holdState=new Promise(resolve=>{release=resolve;});
  try {
    await evaluate('document.querySelector("#save-connection").click()');
    await until(()=>saves.length,1);
    await until(()=>text('board-state'),'小屏尚未连接');
    assert.ok((await text('transport-status')).includes('Wi-Fi 局域网 · 192.168.4.28'));
    assert.equal(await text('board-last-paint'),'暂无记录');
    assert.equal(await evaluate('document.querySelector("#board-dot").classList.contains("live")'),false);
  } finally {release();holdState=null;}
});
