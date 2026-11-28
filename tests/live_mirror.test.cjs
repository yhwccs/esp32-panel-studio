const {test} = require('node:test');
const assert = require('node:assert/strict');
const {readFile} = require('node:fs/promises');
const {createServer} = require('node:http');
const {once} = require('node:events');
const path = require('node:path');
const {setTimeout: wait} = require('node:timers/promises');
const {editorAsset, openEditor, chromeAvailable} = require('./editor_browser.cjs');

// Lossless, solid-colour PNGs in native panel dimensions (blue is landscape).
const frames = {
  '#e201fe': 'iVBORw0KGgoAAAANSUhEUgAAAXAAAAHAAQMAAACBHaEJAAAABlBMVEXiAf7iAf5MSqH2AAAAK0lEQVR42u3BMQEAAADCoPVPbQ0PoAAAAAAAAAAAAAAAAAAAAAAAAAAAeDZSQAABC6YPqAAAAABJRU5ErkJggg==',
  '#fffafe': 'iVBORw0KGgoAAAANSUhEUgAAAXAAAAHAAQMAAACBHaEJAAAABlBMVEX/+v7/+v4vUNmqAAAAK0lEQVR42u3BMQEAAADCoPVPbQ0PoAAAAAAAAAAAAAAAAAAAAAAAAAAAeDZSQAABC6YPqAAAAABJRU5ErkJggg==',
  '#157cb2': 'iVBORw0KGgoAAAANSUhEUgAAAcAAAAFwAQMAAAAVITlFAAAABlBMVEUVfLIVfLLBLST5AAAAK0lEQVR42u3BMQEAAADCoPVPbQlPoAAAAAAAAAAAAAAAAAAAAAAAAAAAeBpR8AAB4m25wgAAAABJRU5ErkJggg=='
};

test('local drag follows the pointer and reconciles with the physical screen', {
  timeout:40000,skip:!chromeAvailable && 'Chromium required'
}, async t=>{
  const dir=path.join(__dirname,'..','desktop','static');
  const layout={pages:['CPU','RAM'].map(name=>({name,type:'metrics',background:'#10181d',cards:[]}))};
  const data={layout,connection:{mode:'usb',port:'COM8',host:''},generation:81,metrics:{},accounts:{},ports:[],
    status:{connected:true,paged:true,display:{mirror:31,page:0,scene:true,settingsLayer:true,settingsStamp:55},
      settings:{page:0,rotation:0,theme:'dark',brightness:75,interval:0}}};
  const pageIds=['first','second'], sheet='settings';
  const assets={first:frames['#e201fe'],second:frames['#fffafe'],settings:frames['#fffafe']};
  let page=0,surface='data',seq=10,answer=200,ackDelay=0;
  const commands=[],loaded=new Set();
  function report(next,view){ page=next;surface=view;seq++; }
  const server=createServer(async(req,res)=>{
    const u=new URL(req.url,'http://localhost');
    const send=(type,body,code=200,headers={})=>{res.writeHead(code,{'Content-Type':type,...headers});res.end(body);};
    const json=(x,code=200)=>send('application/json',JSON.stringify(x),code);
    if(u.pathname==='/api/state')return json(data);
    if(u.pathname==='/api/weather-config')return json({mode:'manual',location:null});
    if(u.pathname==='/api/screen-control'){
      let body='';for await(const chunk of req)body+=chunk;
      commands.push(JSON.parse(body));
      if(ackDelay)await wait(ackDelay);
      return json(answer===200?{ok:true}:{error:'操作未获小屏确认'},answer);
    }
    if(u.pathname==='/api/gesture-layers'){
      const p=Number(u.searchParams.get('page')),neighbor={page:1-p,id:pageIds[1-p]};
      return json({previous:neighbor,next:neighbor,data:pageIds[p],settings:sheet});
    }
    if(u.pathname==='/api/screen-layer'){
      const id=u.searchParams.get('id');loaded.add(id);
      return assets[id]?send('image/png',Buffer.from(assets[id],'base64')):json({},404);
    }
    if(u.pathname==='/api/screen'){
      const tag=()=>'"F'+seq+'"';
      const deadline=Date.now()+115;
      while(req.headers['if-none-match']===tag() && Date.now()<deadline){await wait(8);if(res.destroyed)return;}
      const id=surface==='settings'?sheet:pageIds[page];
      const headers={'ETag':tag(),'X-Panel-Wait':'1','X-Panel-Rotation':'0','X-Panel-Page':page,'X-Panel-Pages':'2',
        'X-Panel-Generation':'81','X-Panel-Surface':surface,'X-Panel-Theme':'dark','X-Panel-Sequence':seq,
        'X-Panel-Sync':'replica','X-Panel-Gestures':'55','X-Panel-Layer':id};
      return req.headers['if-none-match']===tag()?send('image/png','',304,headers):
        send('application/json',JSON.stringify({kind:'page',base:id}),200,headers);
    }
    if(u.pathname==='/api/preview')return send('image/png',Buffer.from(frames['#e201fe'],'base64'));
    const asset=editorAsset(u.pathname);
    if(!asset)return json({},404);
    send(asset[1]+';charset=utf-8',await readFile(path.join(dir,asset[0])));
  });
  server.listen(0,'127.0.0.1');await once(server,'listening');
  t.after(()=>{server.closeAllConnections();server.close();});
  const {call,evaluate}=await openEditor(t,'http://127.0.0.1:'+server.address().port);
  async function until(fn,label){
    const until=Date.now()+5000;
    while(Date.now()<until){if(await fn())return;await wait(15);}
    assert.fail(label);
  }
  const local=()=>evaluate('!!document.querySelector("#screen").dataset.localGesture');
  const shot=(x,y)=>evaluate(`(()=>{const c=document.querySelector('[data-gesture-preview]')||document.querySelector('#preview-image canvas');
    return Array.from(c.getContext('2d').getImageData(${x},${y},1,1).data).slice(0,3).join(',');})()`);
  const purple='226,1,254',white='255,250,254';
  await until(()=>loaded.has(sheet)&&loaded.has('second'),'adjacent page and drawer were prefetched');
  await evaluate('document.querySelector("#screen").scrollIntoView({block:"center"})');
  const r=await evaluate('document.querySelector("#screen").getBoundingClientRect().toJSON()');
  async function pointer(type,x,y){
    await call('Input.dispatchMouseEvent',{type,x:r.left+x*r.width,y:r.top+y*r.height,button:'left',
      buttons:type==='mouseReleased'?0:1,clickCount:1});
  }
  // Hold still and reverse. Merely moving the pointer must not command the real board.
  await pointer('mousePressed',.84,.5);await pointer('mouseMoved',.48,.5);
  await until(async()=>await shot(320,220)===white,'next page becomes visible before release');
  assert.equal(await shot(15,220),purple);
  await wait(290);assert.ok(await local());assert.equal(commands.length,0);
  await pointer('mouseMoved',.8,.5);await wait(160);await pointer('mouseReleased',.8,.5);
  await until(async()=>!await local(),'reversed drag returns to its origin');
  assert.equal(commands.length,0);
  // Commit, then receive an older page report and a delayed final confirmation.
  await pointer('mousePressed',.83,.5);await pointer('mouseMoved',.12,.5);await pointer('mouseReleased',.12,.5);
  await until(()=>commands.length===1,'page command sent');
  assert.equal(commands[0].page,1);
  report(0,'data');await wait(230);assert.equal(await shot(160,220),white);
  report(1,'data');await until(async()=>!await local()&&await shot(180,220)===white,'matching board confirms the prediction');
  // Start the drawer on a contrasting backdrop. Rejecting the command must restore the board.
  report(0,'data');await until(async()=>await shot(180,220)===purple,'external navigation displays true page');
  answer=503;
  await pointer('mousePressed',.5,.025);await pointer('mouseMoved',.5,.43);
  await until(async()=>await shot(180,40)===white,'drawer follows pointer down');
  assert.equal(await shot(180,375),purple);assert.equal(commands.length,1);
  await pointer('mouseMoved',.5,.78);await pointer('mouseReleased',.5,.78);
  await until(()=>commands.length===2,'drawer command sent');
  assert.deepEqual([commands[1].action,commands[1].open],['drawer',true]);
  await until(async()=>!await local()&&await shot(180,40)===purple,'rejected drawer operation reconciles to physical pixels');
  answer=200;report(0,'settings');await until(async()=>await shot(180,400)===white,'physical drawer visible');
  await pointer('mousePressed',.5,.87);await pointer('mouseMoved',.5,.40);
  await until(async()=>await shot(180,370)===purple,'settings moves up and reveals data');
  assert.equal(await shot(180,50),white);assert.equal(commands.length,2);
  await pointer('mouseMoved',.5,.12);await pointer('mouseReleased',.5,.12);
  await until(()=>commands.length===3,'drawer close sent');
  assert.equal(commands[2].open,false);
  report(0,'data');await until(async()=>!await local()&&await shot(180,40)===purple,'authoritative drawer close confirmed');
  // A transport acknowledgment alone must not leave a prediction on screen forever.
  await pointer('mousePressed',.15,.48);await pointer('mouseMoved',.85,.48);await pointer('mouseReleased',.85,.48);
  await until(()=>commands.length===4,'rightward swipe sends one absolute destination');
  await until(async()=>await shot(180,230)===white,'rightward swipe shows the predicted destination');
  await until(async()=>!await local()&&await shot(180,230)===purple,'missing device confirmation eventually restores its last known page');
  assert.equal(commands.length,4);
  // Reverse again immediately after releasing, before either device state is reported.
  await pointer('mousePressed',.84,.5);await pointer('mouseMoved',.12,.5);await pointer('mouseReleased',.12,.5);
  await until(()=>commands.length===5,'first navigation is pending');
  await pointer('mousePressed',.10,.5);await pointer('mouseMoved',.43,.5);
  await until(async()=>await shot(48,220)===purple && await shot(330,220)===white,'second drag uses predicted page as its origin');
  assert.deepEqual(commands.slice(-1).map(x=>x.page),[1]);
  await pointer('mouseMoved',.88,.5);await pointer('mouseReleased',.88,.5);
  await until(()=>commands.length===6,'second navigation committed');
  assert.deepEqual(commands.slice(-2).map(x=>x.page),[1,0]);
  report(1,'data');await wait(200);
  assert.equal(await shot(185,218),purple,'late confirmation of the first operation cannot replace the second');
  report(0,'data');await until(async()=>!await local()&&await shot(180,230)===purple,'the latest destination is confirmed');
  // Both drawer commands can settle between observations and leave the original sequence unchanged.
  await pointer('mousePressed',.5,.025);await pointer('mouseMoved',.5,.76);await pointer('mouseReleased',.5,.76);
  await until(()=>commands.length===7,'open command issued');
  await pointer('mousePressed',.5,.85);await pointer('mouseMoved',.5,.54);
  assert.equal(await shot(170,428),purple,'second gesture reveals the original data page immediately');
  await pointer('mouseMoved',.5,.13);await pointer('mouseReleased',.5,.13);
  await until(()=>commands.length===8,'close command issued');
  assert.deepEqual(commands.slice(-2).map(x=>x.open),[true,false]);
  await wait(140);assert.ok(await local(),'an immediately cached copy cannot confirm this round trip');
  await until(async()=>!await local()&&await shot(180,230)===purple,'a fresh read confirms the unchanged final frame');
  ackDelay=2200;
  await pointer('mousePressed',.84,.5);await pointer('mouseMoved',.12,.5);await pointer('mouseReleased',.12,.5);
  await until(()=>commands.length===9,'delayed navigation accepted for delivery');
  await wait(1900);
  assert.ok(await local(),'slow transport must keep the prediction until the command has a chance to execute');
  assert.equal(await shot(180,230),white);
  report(1,'data');
  await until(async()=>!await local()&&await shot(180,230)===white,'fresh physical sample after a delayed acknowledgement');
});

test('physical screen and controls stay bidirectional without overwriting a layout draft', {
  timeout:50000,skip:!chromeAvailable && 'Chromium required'
}, async t => {
  const dir=path.join(__dirname,'..','desktop','static');
  const layout={pages:['CPU','RAM','天气'].map(name=>({name,type:'metrics',background:'#10181d',
    cards:[{metric:'cpu',label:name,color:'#fa0723'}]}))};
  const target={mode:'wifi',port:'COM8',host:'192.168.2.37'};
  const display={mirror:7,current:true,surface:'data',page:2,paints:4};
  const status={connected:true,paged:true,display,settings:{page:2,rotation:0,theme:'light',brightness:75,interval:0}};
  const data={layout,connection:target,status,generation:52,metrics:{},accounts:{},ports:[]};
  const actions=[];
  let page=2,rotation=0,surface='data',seq=7,notModified=0,drafts=0,fail=false,color='#e201fe',boardGeneration=52,boardPages=3;
  let burst=0, longPoll=true, corrupt=false;
  const server=createServer(async(req,res)=>{
    const u=new URL(req.url,'http://localhost');
    const json=(body,status=200)=>{res.writeHead(status,{'Content-Type':'application/json'});res.end(JSON.stringify(body));};
    if(u.pathname==='/api/state') return json(data);
    if(u.pathname==='/api/weather-config') return json({mode:'manual',location:null});
    if(u.pathname==='/api/layout'){
      let raw='';for await(const part of req) raw+=part;
      data.layout=JSON.parse(raw);data.generation=++boardGeneration;seq++;page=0;
      return json({ok:true,generation:data.generation});
    }
    if(u.pathname==='/api/screen-control'){
      let raw='';for await(const part of req) raw+=part;
      const body=JSON.parse(raw);actions.push(body);
      if(body.action==='page'){page=body.page;surface='data';}
      if(body.action==='drawer')surface=body.open?'settings':'data';
      seq++;
      return json({ok:true});
    }
    if(u.pathname==='/api/screen'){
      assert.equal(u.searchParams.get('wait'),'1');
      const deadline=Date.now()+150;
      while(longPoll && !fail && !burst && req.headers['if-none-match']==='"screen-'+seq+'"' && Date.now()<deadline) {
        await wait(10);
        if(res.destroyed) return;
      }
      if(fail) return json({error:'测试连接已断开'},503);
      if(burst>0){burst--;seq++;color=burst%2?'#fffafe':'#e201fe';}
      assert.ok(['52','53'].includes(u.searchParams.get('generation')));
      const tag='"screen-'+seq+'"';
      const headers={'Content-Type':'image/png','ETag':tag,'X-Panel-Rotation':rotation,'X-Panel-Page':page,
        'X-Panel-Generation':boardGeneration,'X-Panel-Pages':boardPages,'X-Panel-Surface':surface,'X-Panel-Theme':'light','X-Panel-Sequence':seq};
      if(longPoll) headers['X-Panel-Wait']='1';
      if(req.headers['if-none-match']===tag){notModified++;res.writeHead(304,headers);return res.end();}
      res.writeHead(200,headers);
      return res.end(corrupt ? Buffer.from('broken PNG') : Buffer.from(frames[color],'base64'));
    }
    if(u.pathname==='/api/preview'){
      drafts++;res.writeHead(200,{'Content-Type':'image/svg+xml'});
      return res.end('<svg xmlns="http://www.w3.org/2000/svg" width="368" height="448"/>');
    }
    const asset=editorAsset(u.pathname);
    if(!asset) return json({},404);
    res.writeHead(200,{'Content-Type':asset[1]+';charset=utf-8'});
    res.end(await readFile(path.join(dir,asset[0])));
  });
  server.listen(0,'127.0.0.1'); await once(server,'listening');
  t.after(()=>{server.closeAllConnections();server.close();});
  const {evaluate,call}=await openEditor(t,'http://127.0.0.1:'+server.address().port);
  async function until(get,wanted){
    const stop=Date.now()+4500;
    while(Date.now()<stop){ if(await get()===wanted)return; await wait(35); }
    assert.equal(await get(),wanted);
  }
  const indicator=()=>evaluate('document.querySelector("#page-indicator").textContent');
  const source=()=>evaluate('document.querySelector("#screen-source").value');
  const text=id=>evaluate('document.querySelector("#'+id+'").textContent');
  const click=id=>evaluate('document.querySelector("#'+id+'").click()');
  const pixel=()=>evaluate(`Array.from(document.querySelector("#preview-image canvas").getContext("2d").getImageData(1,1,1,1).data).slice(0,3).join(",")`);
  await until(indicator,'3 / 3');assert.equal(await source(),'live');assert.equal(await pixel(),'226,1,254');
  await until(()=>notModified>0,true); assert.equal(drafts,0);
  await evaluate(`window.firstCanvas=document.querySelector("#preview-image canvas"); window.frameTimes=[];
    new MutationObserver(()=>frameTimes.push(performance.now())).observe(document.querySelector("#screen"),
      {attributes:true, attributeFilter:["data-mirror-sequence"]});`);
  burst=8;
  await until(()=>evaluate('frameTimes.length>=8'),true);
  const span=await evaluate('frameTimes[7]-frameTimes[0]');
  assert.ok(span<1000, 'eight ready frames should paint without 300 ms sleeps; elapsed '+span+' ms');
  t.diagnostic('Eight ready native-resolution PNGs committed in '+Math.round(span)+' ms from first to eighth (local fixture).');
  assert.ok(await evaluate('firstCanvas===document.querySelector("#preview-image canvas")'));
  assert.equal(await evaluate('Number(document.querySelector("#screen").dataset.mirrorSequence)'),seq);
  // Old services return immediate 304s. Idle clients must back off.
  longPoll=false;
  const previous=notModified;
  await wait(550);
  assert.ok(notModified>previous && notModified-previous<=10, 'idle legacy polling must be bounded');
  boardGeneration=0;boardPages=0;page=0;surface='waiting';seq++;color='#fffafe';
  await until(()=>text('preview-state'),'小屏正在同步布局');assert.equal(await pixel(),'255,250,254');
  assert.equal(await indicator(),'— / —');
  assert.equal(await evaluate('document.querySelector(".page-tab").disabled'),true);
  assert.equal(await evaluate('!!document.querySelector(".page-tab[aria-current]")'),false);
  boardGeneration=52;boardPages=3;page=2;surface='data';seq++;
  await until(indicator,'3 / 3');
  await click('next-page');await until(indicator,'1 / 3');
  assert.deepEqual(actions.at(-1),{action:'page',page:0,target,generation:52});
  await evaluate('document.querySelectorAll(".page-tab")[1].click()');
  await until(indicator,'2 / 3');
  // A physical button goes to the third page; no echo command to the panel.
  page=2;seq++;const written=actions.length;
  await until(indicator,'3 / 3');assert.equal(actions.length,written);
  assert.equal(await evaluate('document.querySelector("#page-name").value'),'天气');
  await click('mirror-drawer');await until(()=>text('mirror-drawer'),'收起设置');
  assert.equal(await evaluate('getComputedStyle(document.querySelector("#watch-drawer")).display'),'none');
  // The real drawer's pixels and touch coordinates rotate together.
  rotation=90;color='#157cb2';seq++;
  await until(()=>text('preview-resolution'),'448 × 368 px');assert.equal(await pixel(),'21,124,178');
  await evaluate('document.querySelector("#screen").scrollIntoView({block:"center"})');
  const bounds=await evaluate('document.querySelector("#screen").getBoundingClientRect().toJSON()');
  async function touch(type,rx,ry){
    await call('Input.dispatchMouseEvent',{type,x:bounds.left+rx*bounds.width,y:bounds.top+ry*bounds.height,
      button:'left',buttons:type==='mouseReleased'?0:1,clickCount:1});
  }
  const priorActions = actions.length;
  for (const [app,name] of [['functions','功能菜单'],['mouse','模拟鼠标']]) {
    surface=app;seq++;
    await until(indicator,name);
    assert.equal(await text('preview-state'),'真机画面已同步');
    assert.equal(await evaluate('document.querySelector("#next-page").disabled && document.querySelector("#mirror-drawer").disabled'),true);
    await touch('mousePressed',.5,.015);await touch('mouseReleased',.5,.7);
    await click('next-page');await click('mirror-drawer');
  }
  surface='settings';seq++;
  await until(indicator,'3 / 3');
  assert.equal(actions.length,priorActions);
  await touch('mousePressed',.7,.2);await touch('mouseReleased',.7,.2);
  await until(()=>actions.at(-1).action,'tap');
  assert.equal(actions.at(-1).rotation,90);
  assert.ok(Math.abs(actions.at(-1).x-313)<=1 && Math.abs(actions.at(-1).y-73)<=1);
  await touch('mousePressed',.5,.8);await touch('mouseReleased',.5,.36);
  await until(()=>text('mirror-drawer'),'打开设置');
  await touch('mousePressed',.77,.6);await touch('mouseReleased',.25,.6);
  await until(indicator,'1 / 3');
  await touch('mousePressed',.5,.015);await touch('mouseReleased',.5,.60);
  await until(()=>text('mirror-drawer'),'收起设置');
  await evaluate('document.querySelector("#screen").focus()');
  await call('Input.dispatchKeyEvent',{type:'keyDown',key:'Escape',code:'Escape'});
  await until(()=>text('mirror-drawer'),'打开设置');
  const edits=actions.length;
  await evaluate(`{const input=document.querySelector('#page-name'); input.value='本地草稿'; input.dispatchEvent(new Event('input'));}`);
  await until(source,'draft');await until(()=>drafts>0,true);assert.equal(actions.length,edits);
  assert.equal(await evaluate('document.querySelector("#screen").hasAttribute("data-mirror-sequence")'),false);
  await evaluate(`{const s=document.querySelector('#screen-source');s.value='live';s.dispatchEvent(new Event('change'));}`);
  await until(indicator,'1 / 3');await click('next-page');await until(indicator,'2 / 3');
  assert.equal(await evaluate('document.querySelector("#page-name").value'),'本地草稿');
  await click('undo');await until(()=>evaluate('document.querySelector("#page-name").value'),'RAM');
  fail=true;await until(()=>text('preview-state'),'保留上次真机画面');
  assert.equal(await evaluate('document.querySelector("#next-page").disabled'),true);
  fail=false;await until(()=>text('preview-state'),'真机画面已同步');
  assert.equal(await source(),'live');
  const savedSequence=await evaluate('document.querySelector("#screen").dataset.mirrorSequence');
  seq++;corrupt=true;
  await until(()=>text('preview-state'),'保留上次真机画面');
  assert.equal(await pixel(),'21,124,178');
  assert.equal(await evaluate('document.querySelector("#screen").dataset.mirrorSequence'),savedSequence);
  corrupt=false;await until(()=>text('preview-state'),'真机画面已同步');
  await evaluate(`{const input=document.querySelector('#page-name');input.value='保存到第二页';input.dispatchEvent(new Event('input'));}`);
  await until(source,'draft');
  await click('save-layout');
  await until(()=>actions.at(-1).generation,53);
  assert.equal(actions.at(-1).page,1);
  await until(indicator,'2 / 3');
});

test('the browser composes confirmed positions, corrects missing layers and calibrates against real pixels', {
  timeout:30000,skip:!chromeAvailable && 'Chromium required'
}, async t => {
  const dir=path.join(__dirname,'..','desktop','static');
  const layout={pages:['一','二'].map(name=>({name,type:'metrics',background:'#10181d',cards:[]}))};
  const data={layout,connection:{mode:'usb',port:'COM8',host:''},generation:83,metrics:{},accounts:{},ports:[],
    status:{connected:true,paged:true,display:{mirror:31,page:0},settings:{page:0,rotation:0,theme:'dark',brightness:75,interval:0}}};
  const purple='page:live/1', sheet='drawer:settings', white='page:white', missing='expired', late='queued';
  // The drawer is white on its upper half and blue on its lower half.
  const layers={[purple]:frames['#e201fe'],[white]:frames['#fffafe'],[late]:frames['#e201fe'],
    [sheet]:'iVBORw0KGgoAAAANSUhEUgAAAXAAAAHAAQMAAACBHaEJAAAABlBMVEX///8VfLLpyla/AAAASUlEQVR42u3KsQ0AMAgDsND/f4Yb2Cpkz04AAAAAAAAAAAAAbqle9Rdd13Vd13Vd13Vd13Vd13Vd13Vd13Vd13Vd13Vd1/XP+wBIpAK/9NDzCgAAAABJRU5ErkJggg=='};
  let sequence=31,recipe={kind:'page',base:purple},surface='data',actions=0,calibrations=0,fullReads=0;
  const assets=[];
  function publish(next){
    sequence+=3; // Intermediate device reports may be dropped.
    recipe=next;
    surface=recipe.kind==='page'?'data':'transition';
  }
  const server=createServer(async(req,res)=>{
    const url=new URL(req.url,'http://localhost'), q=url.searchParams;
    const send=(type,body,status=200,headers={})=>{res.writeHead(status,{'Content-Type':type,...headers});res.end(body);};
    if(url.pathname==='/api/state') return send('application/json',JSON.stringify(data));
    if(url.pathname==='/api/weather-config') return send('application/json','{"mode":"manual","location":null}');
    if(url.pathname==='/api/screen-control'){actions++;return send('application/json','{"ok":true}');}
    if(url.pathname==='/api/screen-layer'){
      const id=q.get('id'); assets.push(id); assert.equal(q.get('generation'),'83');
      if(id===late) await wait(220);
      return layers[id] ? send('image/png',Buffer.from(layers[id],'base64')) : send('text/plain','expired',404);
    }
    if(url.pathname==='/api/screen'){
      const mode=q.get('mode'),calibrate=q.get('calibrate')==='1';
      assert.ok(mode==='replica'||mode==='full');
      const tag=()=>'"'+mode+'-'+sequence+'"';
      const deadline=Date.now()+180;
      while(!calibrate && req.headers['if-none-match']===tag() && Date.now()<deadline) {
        await wait(8); if(res.destroyed)return;
      }
      const sync=calibrate?'calibrated':mode;
      const headers={'ETag':tag(),'X-Panel-Wait':'1','X-Panel-Rotation':'0','X-Panel-Page':'0','X-Panel-Pages':'2',
        'X-Panel-Generation':'83','X-Panel-Surface':surface,'X-Panel-Theme':'dark','X-Panel-Sequence':sequence,'X-Panel-Sync':sync};
      if(calibrate){calibrations++;assert.equal(req.headers['if-none-match'],undefined);}
      if(!calibrate && req.headers['if-none-match']===tag())return send('image/png','',304,headers);
      if(mode==='full'||calibrate){fullReads++;headers['X-Panel-Layer']=white;return send('image/png',Buffer.from(frames['#fffafe'],'base64'),200,headers);}
      return send('application/json',JSON.stringify(recipe),200,headers);
    }
    if(url.pathname==='/api/preview') return send('image/png',Buffer.from(frames['#fffafe'],'base64'));
    const asset=editorAsset(url.pathname);
    if(!asset)return send('text/plain','',404);
    send(asset[1]+';charset=utf-8',await readFile(path.join(dir,asset[0])));
  });
  server.listen(0,'127.0.0.1');await once(server,'listening');
  t.after(()=>{server.closeAllConnections();server.close();});
  const {evaluate,call}=await openEditor(t,'http://127.0.0.1:'+server.address().port);
  async function until(predicate){
    const deadline=Date.now()+3000;
    while(Date.now()<deadline){if(await predicate())return;await wait(12);}
    assert.ok(await predicate(),'expected the confirmed board state to reach the browser');
  }
  const rendered=()=>evaluate('Number(document.querySelector("#screen").dataset.mirrorSequence)');
  const pixel=(x,y)=>evaluate('Array.from(document.querySelector("#screen canvas").getContext("2d").getImageData('+x+','+y+',1,1).data).slice(0,3).join(",")');
  const mode=value=>evaluate(`{const s=document.querySelector('#mirror-mode');s.value='${value}';s.dispatchEvent(new Event('change'));}`);
  const shown=()=>until(async()=>await rendered()===sequence);
  await shown();
  assert.equal(await pixel(0,0),'226,1,254');assert.deepEqual(assets,[purple]);
  await evaluate('document.querySelector("#next-page").click()');
  await until(()=>actions===1); await wait(90);
  assert.equal(await rendered(),31);assert.equal(await pixel(300,0),'226,1,254');
  publish({kind:'slide',base:purple,sheet:white,extent:90,direction:1});await shown();
  assert.equal(await pixel(277,100),'226,1,254');assert.equal(await pixel(278,100),'255,250,254');
  publish({kind:'slide',base:purple,sheet:white,extent:13,direction:-1});await shown();
  assert.equal(await pixel(12,100),'255,250,254');assert.equal(await pixel(13,100),'226,1,254');
  publish({kind:'drawer',base:purple,sheet,extent:70});await shown();
  assert.equal(await pixel(1,0),'21,124,178');assert.equal(await pixel(1,70),'226,1,254');
  publish({kind:'drawer',base:purple,sheet,extent:17});await shown();
  assert.equal(await pixel(1,16),'21,124,178');assert.equal(await pixel(1,17),'226,1,254');
  publish({kind:'functions',base:purple,sheet,extent:70});await shown();
  assert.equal(await pixel(1,377),'226,1,254');assert.equal(await pixel(1,378),'255,255,255');
  assert.equal(await evaluate('document.getElementById("next-page").disabled'),true);
  assert.deepEqual(assets,[purple,white,sheet]);assert.equal(fullReads,0);
  publish({kind:'page',base:missing});await shown();
  assert.equal(await pixel(0,0),'255,250,254');assert.equal(fullReads,1);
  publish({kind:'page',base:purple});
  await evaluate('document.querySelector("#mirror-calibrate").click()');
  await until(()=>calibrations===1);await shown();
  assert.equal(await pixel(0,0),'255,250,254');
  await until(async()=>/上次真机校准/.test(await evaluate('document.querySelector("#mirror-calibrate").title')));
  publish({kind:'page',base:late});await until(()=>assets.includes(late));
  await mode('full');await shown();await wait(260);
  assert.equal(await pixel(0,0),'255,250,254');
  assert.equal(await evaluate('document.querySelector("#preview-state").textContent'),'完整镜像已同步');
  publish({kind:'page',base:purple});await mode('replica');await shown();
  await until(async()=>await pixel(0,0)==='226,1,254');
  assert.equal(await evaluate('document.querySelector("#preview-state").textContent'),'状态副本已同步');
  await t.test('interpolation stays between confirmed extents, leaves reads running, and yields immediately to corrections',async()=>{
    // Control the browser's paint clock while HTTP requests continue normally.
    await evaluate(`window.paintClock={next:0,jobs:new Map(),raf:window.requestAnimationFrame,cancel:window.cancelAnimationFrame};
      window.requestAnimationFrame=cb=>{let id=++paintClock.next;paintClock.jobs.set(id,{cb,at:performance.now()});return id;};
      window.cancelAnimationFrame=id=>paintClock.jobs.delete(id);
      paintClock.step=ms=>{const [id,job]=paintClock.jobs.entries().next().value;paintClock.jobs.delete(id);job.cb(job.at+ms);};
      paintClock.whiteColumns=()=>{const row=document.querySelector("#screen canvas").getContext("2d").getImageData(0,0,368,1).data;
        let count=0;for(let x=0;x<368;x++)if(row[x*4]===255)count++;return count;};`);
    const pending=()=>evaluate('paintClock.jobs.size');
    const whiteColumns=()=>evaluate('paintClock.whiteColumns()');
    try {
      publish({kind:'slide',base:purple,sheet:white,extent:120,direction:1});
      await until(async()=>await pending()===1);
      await evaluate('paintClock.step(20)');
      const forward=await whiteColumns();
      assert.ok(forward>0 && forward<120,'first interpolation starts from the verified static layer');
      assert.equal(await evaluate('document.querySelector("#screen").hasAttribute("data-mirror-sequence")'),false);
      const queued=await evaluate('paintClock.next');
      publish({kind:'slide',base:purple,sheet:white,extent:12,direction:1});
      await until(async()=>await evaluate('paintClock.next')>queued);
      await evaluate('paintClock.step(18)');
      const reverse=await whiteColumns();
      assert.ok(reverse>=12 && reverse<forward,'reversal stays within the newly confirmed interval');
      await evaluate('window.staleTick=paintClock.jobs.values().next().value.cb');
      publish({kind:'page',base:white});await shown();
      assert.equal(await pending(),0);
      await evaluate('staleTick(performance.now()+1000)');
      assert.equal(await whiteColumns(),368);assert.equal(await rendered(),sequence);
      publish({kind:'drawer',base:purple,sheet:white,extent:80});await until(async()=>await pending()===1);
      await evaluate('window.staleTick=paintClock.jobs.values().next().value.cb; document.querySelector("#mirror-calibrate").click()');
      await until(()=>calibrations===2);await shown();
      await evaluate('staleTick(performance.now()+1000)');
      assert.equal(await whiteColumns(),368);assert.equal(await pending(),0);
      await call('Emulation.setEmulatedMedia',{features:[{name:'prefers-reduced-motion',value:'reduce'}]});
      publish({kind:'slide',base:white,sheet:purple,extent:80,direction:1});
      await shown();assert.equal(await pending(),0);assert.equal(await whiteColumns(),288);
    } finally {
      await evaluate('window.requestAnimationFrame=paintClock.raf;window.cancelAnimationFrame=paintClock.cancel;');
      await call('Emulation.setEmulatedMedia',{features:[]});
    }
  });
  await evaluate(`{const s=document.querySelector('#screen-source');s.value='draft';s.dispatchEvent(new Event('change'));}`);
  assert.ok(await evaluate('document.querySelector("#mirror-calibrate").hidden && document.querySelector("#mirror-mode").parentElement.hidden'));
});
