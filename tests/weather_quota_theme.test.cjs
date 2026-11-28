const {test} = require('node:test');
const assert = require('node:assert/strict');
const {once} = require('node:events');
const {readFile} = require('node:fs/promises');
const {createServer} = require('node:http');
const path = require('node:path');
const {setTimeout: wait} = require('node:timers/promises');
const {editorAsset, openEditor, chromeAvailable} = require('./editor_browser.cjs');

test('location, quota sources and display themes use independent settings', {
  timeout:30000, skip:!chromeAvailable && 'Set CHROME_PATH to run the Chromium test'
}, async t => {
  const page = {type:'metrics',name:'首页',background:'#10181d',cards:[{metric:'cpu',label:'CPU',color:'#888888'}]};
  const data = {layout:{pages:[page]},connection:{mode:'usb',port:'COM41',host:''},ports:[],metrics:{},accounts:{},
    status:{connected:true,paged:true,settings:{page:0,rotation:0,brightness:85,interval:0,theme:'dark'}}};
  const writes=[], previews=[], themes=[];
  let config={mode:'auto',location:null}, savedKey=false, configReads=0;
  const server=createServer(async (req,res)=>{
    const reply = value => {res.writeHead(200,{'Content-Type':'application/json'});res.end(JSON.stringify(value));};
    let raw='';for await(const chunk of req) raw+=chunk;
    const body = raw ? JSON.parse(raw) : null;
    if(req.url==='/api/state') return reply(data);
    if(req.url==='/api/weather-config') {
      if (!body && ++configReads === 1) {
        res.writeHead(503,{'Content-Type':'application/json'});return res.end('{"error":"测试首次连接失败"}');
      }
      if(body) {
        const {name,latitude,longitude,mode}=body;
        writes.push(body);
        if (body.expectedRevision!==undefined && body.expectedRevision!==config.revision) return reply({...config,superseded:true});
        config={mode,location:{name,latitude,longitude}};
      }
      return reply(config);
    }
    if(req.url==='/api/weather-search') return reply({results:[{name:'杭州',region:'浙江',country:'中国',latitude:30.25,longitude:120.16}]});
    if(req.url==='/api/layout') {data.layout=body;return reply({ok:true});}
    if(req.url==='/api/display-settings') {
      themes.push(body);Object.assign(data.status.settings,body.changes);return reply({settings:data.status.settings});
    }
    if(req.url.startsWith('/api/preview?')){
      previews.push(new URL(req.url,'http://localhost').searchParams.get('theme'));
      res.writeHead(200,{'Content-Type':'image/svg+xml'});return res.end('<svg xmlns="http://www.w3.org/2000/svg" width="368" height="448"/>');
    }
    if(req.url==='/api/deepseek-connection') {
      if(!body) return reply({saved:savedKey,source:savedKey?'saved':'none'});
      assert.equal(body.key,'test-key');
      savedKey=true;
      data.accounts.deepseek={plan:'可用',status:'已读取',windows:[{id:'cny:total',label:'人民币可用余额',detail:'¥10.00',percent:null}]};
      return reply({ok:true,account:data.accounts.deepseek});
    }
    if(req.url==='/api/deepseek-disconnect') {savedKey=false;delete data.accounts.deepseek;return reply({ok:true,message:'已恢复使用环境变量中的 Key。'});}
    const asset=editorAsset(req.url);
    if(!asset){res.writeHead(404);return res.end();}
    const [file,type]=asset;
    let source=await readFile(path.join(__dirname,'../desktop/static',file),'utf8');
    if(req.url==='/') {
      const fixture='window.fixes=[];window.geoDelays=[];const timer=window.setTimeout;window.setTimeout=(fn,ms,...args)=>ms===30000?geoDelays.push(fn):timer(fn,ms,...args);'+
        'Object.defineProperty(navigator,"geolocation",{value:{getCurrentPosition(ok,fail){window.fixes.push({ok,fail})}}});';
      source=source.replace('<script defer','<script>'+fixture+'</script><script defer');
    }
    res.writeHead(200,{'Content-Type':type+';charset=utf-8'});res.end(source);
  });
  server.listen(0,'127.0.0.1');await once(server,'listening');
  t.after(()=>{server.closeAllConnections();server.close();});
  const {call,evaluate}=await openEditor(t,'http://127.0.0.1:'+server.address().port);
  const q=id=>'document.getElementById('+JSON.stringify(id)+')';
  const click=id=>evaluate(q(id)+'.click()');
  const set=(id,value,event)=>evaluate('{const e='+q(id)+';e.value='+JSON.stringify(value)+';e.dispatchEvent(new Event('+JSON.stringify(event)+'));}');
  async function until(check) {
    for(let i=0;i<140;i++){if(await check())return;await wait(25);}
    assert.fail(String(check));
  }
  await until(()=>evaluate('window.fixes.length === 1'));
  assert.ok(configReads >= 2);
  await click('tab-weather');await set('weather-query','杭州','input');
  await evaluate(q('weather-search-form')+'.requestSubmit()');
  await until(()=>evaluate('!!document.querySelector(".weather-result")'));
  await evaluate('document.querySelector(".weather-result").click()');
  await until(()=>config.mode==='manual');
  await evaluate('window.fixes[0].ok({coords:{latitude:12.0004,longitude:33.22}})');
  await wait(100);
  assert.equal(writes.length,1);
  assert.equal(config.location.name,'杭州');
  await click('tab-layout');await click('add-page');await set('page-type','weather','change');
  assert.equal(await evaluate(q('add-account')+'.disabled'),true);
  await click('save-layout');
  await until(()=>data.layout.pages[1]?.type==='weather');
  assert.equal(data.layout.pages[1].name,'天气');
  await call('Page.reload',{});
  await until(()=>evaluate('performance.getEntriesByType("navigation")[0]?.type==="reload" && typeof weatherConfig!=="undefined" && weatherConfig?.mode==="manual"'));
  assert.equal(await evaluate('window.fixes.length'),0);
  await click('tab-weather');await click('locate-weather');
  await evaluate('window.fixes[0].fail({code:1})');
  assert.match(await evaluate(q('weather-config-status')+'.textContent'),/定位权限/);
  await click('locate-weather');
  await evaluate('window.fixes[1].ok({coords:{latitude:23.1234,longitude:113.5678}})');
  await until(()=>config.mode==='auto');
  assert.deepEqual(writes.at(-1),{mode:'auto',name:'当前位置',latitude:23.12,longitude:113.57,passive:false});
  await click('tab-quota');await click('connect-deepseek');await set('deepseek-key','test-key','input');await click('deepseek-save');
  await until(()=>evaluate(q('deepseek-remove')+'.hidden === false'));
  assert.equal(await evaluate(q('deepseek-key')+'.value'),'');
  assert.ok(savedKey);
  await evaluate('window.confirm=()=>true');await click('deepseek-remove');
  await until(()=>evaluate(q('deepseek-status')+'.textContent.includes("环境变量")'));
  assert.equal(savedKey,false);
  await click('deepseek-close');
  await click('tab-layout');
  await evaluate('document.getElementById("screen").dispatchEvent(new KeyboardEvent("keydown",{key:"ArrowDown"}))');
  await evaluate('document.querySelector("[data-setting=theme] [data-value=light]").click()');
  await until(()=>previews.at(-1)==='light');
  assert.equal(themes.length,0);
  assert.equal(await evaluate(q('screen')+'.dataset.theme'),'light');
  assert.ok(await evaluate('document.querySelector("#layout-view #device-theme").checkVisibility()'));
  await set('device-theme','light','change');
  await until(()=>themes.length===1);
  assert.deepEqual(themes[0],{target:{mode:'usb',port:'COM41'},changes:{theme:'light'}});
  await evaluate('window.beforeReload=true');
  await call('Page.reload',{});
  await until(()=>evaluate('!window.beforeReload && window.fixes?.length===1'));
  await evaluate('window.fixes[0].ok({coords:{latitude:19.4562,longitude:107.8918}})');
  await until(()=>writes.at(-1)?.passive===true);
  assert.deepEqual(writes.at(-1),{mode:'auto',name:'当前位置',latitude:19.46,longitude:107.89,passive:true});
  const publishCity=(name,revision)=>{
    config={mode:'manual',location:{name,latitude:30.45,longitude:118.52},revision};
    data.weather={...config,status:'ready'};
  };
  publishCity('苏州',3);
  await call('Runtime.evaluate',{expression:'poll()',awaitPromise:true});
  await until(()=>evaluate(q('weather-location')+'.textContent==="苏州"'));
  await click('tab-weather');await click('locate-weather');
  publishCity('昆山',4);
  await call('Runtime.evaluate',{expression:'poll()',awaitPromise:true});
  await until(()=>evaluate(q('weather-location')+'.textContent==="昆山"'));
  await evaluate('window.fixes[1].ok({coords:{latitude:0,longitude:0}})');
  await until(()=>evaluate(q('weather-config-status')+'.textContent.includes("较新的选择")'));
  assert.equal(writes.at(-1).expectedRevision,3);
  assert.equal(config.location.name,'昆山');
  await call('Emulation.setDeviceMetricsOverride',{width:360,height:740,deviceScaleFactor:1,mobile:true});
  for (const tab of ['quota','weather','layout','connection']){
    await click('tab-'+tab);
    assert.equal(await evaluate('document.documentElement.scrollWidth <= window.innerWidth'),true,tab);
  }
  async function defaultFailure(code) {
    config={mode:'auto',location:null,revision:config.revision+1};
    data.weather={...config,status:'unconfigured'};
    await evaluate('window.beforeReload=true');
    await call('Page.reload',{});
    await until(()=>evaluate('!window.beforeReload && window.fixes?.length===1'));
    await evaluate('fixes[0].fail({code:'+code+'})');
  }
  await defaultFailure(2);
  await evaluate('geoDelays.shift()();fixes[1].fail({code:3})');
  assert.equal(await evaluate('geoDelays.length'),0);
  assert.equal(await evaluate('fixes.length'),2);
  await defaultFailure(1);
  assert.equal(await evaluate('geoDelays.length'),0);
  await defaultFailure(3);
  publishCity('银川',config.revision+1);
  await call('Runtime.evaluate',{expression:'poll()',awaitPromise:true});
  await until(()=>evaluate(q('weather-location')+'.textContent==="银川"'));
  await evaluate('geoDelays.shift()()');
  assert.equal(await evaluate('fixes.length'),1);
  await defaultFailure(2);
  await evaluate('state.exited=true;geoDelays.shift()()');
  assert.equal(await evaluate('fixes.length'),1);
});
