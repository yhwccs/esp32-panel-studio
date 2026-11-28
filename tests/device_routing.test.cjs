const {test} = require('node:test');
const assert = require('node:assert/strict');
const {createServer} = require('node:http');
const {readFile} = require('node:fs/promises');
const {once} = require('node:events');
const {setTimeout: wait} = require('node:timers/promises');
const path = require('node:path');
const {editorAsset,openEditor,chromeAvailable} = require('./editor_browser.cjs');

test('the selected screen, route changes and disconnections stay distinct from background data sync', {
  timeout:30000,skip:!chromeAvailable && 'Chromium required'
},async t=>{
  const [a,b]=['cafe00000101','cafe00000202'];
  const data={layout:{pages:['A','B'].map(name=>({name,type:'metrics',background:'#10181d',cards:[]}))},
    connection:{mode:'usb',port:'COM8',host:'192.168.2.8'},selectedDeviceId:a,controlEpoch:8,generation:4,
    devices:[{id:a,port:'COM8',host:'192.168.2.8',usbPresent:true,connected:true,mode:'usb'},
      {id:b,port:'COM9',host:'192.168.2.9',usbPresent:true,connected:true,mode:'usb'}],
    metrics:{},accounts:{},ports:[],status:{connected:true,connectionState:'connected',paged:true,lastProbeAt:Date.now()/1000,
      display:{mirror:2,current:true,paints:5,surface:'data'},settings:{brightness:75,rotation:0,theme:'dark',interval:0}}};
  const images={
    [a]:'iVBORw0KGgoAAAANSUhEUgAAAXAAAAHAAQMAAACBHaEJAAAABlBMVEXiAf7iAf5MSqH2AAAAK0lEQVR42u3BMQEAAADCoPVPbQ0PoAAAAAAAAAAAAAAAAAAAAAAAAAAAeDZSQAABC6YPqAAAAABJRU5ErkJggg==',
    [b]:'iVBORw0KGgoAAAANSUhEUgAAAXAAAAHAAQMAAACBHaEJAAAABlBMVEX/+v7/+v4vUNmqAAAAK0lEQVR42u3BMQEAAADCoPVPbQ0PoAAAAAAAAAAAAAAAAAAAAAAAAAAAeDZSQAABC6YPqAAAAABJRU5ErkJggg=='
  };
  const actions=[],reads=[];
  const server=createServer(async(req,res)=>{
    const u=new URL(req.url,'http://localhost');
    const send=(body,type='application/json',code=200,h={})=>{res.writeHead(code,{'Content-Type':type,...h});res.end(body);};
    if(u.pathname==='/api/state') return send(JSON.stringify(data));
    if(u.pathname==='/api/startup') return send('{"available":true,"enabled":false}');
    if(u.pathname==='/api/weather-config') return send('{"mode":"manual","location":null}');
    if(u.pathname==='/api/screen'){
      const epoch=Number(u.searchParams.get('controlEpoch'));reads.push(epoch);
      if(epoch!==data.controlEpoch) return send('{}','application/json',409);
      const id=data.selectedDeviceId,tag='"'+epoch+'"';
      const h={'ETag':tag,'X-Panel-Wait':'1','X-Panel-Rotation':'0','X-Panel-Page':'0','X-Panel-Pages':'2',
        'X-Panel-Generation':'4','X-Panel-Surface':'data','X-Panel-Theme':'dark','X-Panel-Sequence':'5'};
      if(req.headers['if-none-match']===tag){await wait(90);return send('','image/png',304,h);}
      return send(Buffer.from(images[id],'base64'),'image/png',200,h);
    }
    if(req.method==='POST'){
      let raw='';for await(const part of req)raw+=part;
      const body=JSON.parse(raw);actions.push([u.pathname,body]);
      if(u.pathname==='/api/active-device'){
        assert.equal(body.deviceId,data.selectedDeviceId);assert.equal(body.controlEpoch,data.controlEpoch);
        data.selectedDeviceId=body.id || a;data.connection.mode='usb';data.status.connectionState='connected';
        data.status.connected=true;data.controlEpoch++;data.status.lastProbeAt=Date.now()/1000;
      }
      if(u.pathname==='/api/display-settings'){Object.assign(data.status.settings,body.changes);return send(JSON.stringify({settings:data.status.settings}));}
      if(u.pathname==='/api/wifi-scan') return send(JSON.stringify({networks:[{ssid:"Fixture network",rssi:-57,secure:true}]}));
      return send('{"ok":true}');
    }
    const asset=editorAsset(u.pathname);
    if(!asset)return send('{}','application/json',404);
    send(await readFile(path.join(__dirname,'../desktop/static',asset[0])),asset[1]+';charset=utf-8');
  });
  server.listen(0,'127.0.0.1');await once(server,'listening');
  t.after(()=>{server.closeAllConnections();server.close();});
  const {evaluate,call}=await openEditor(t,'http://127.0.0.1:'+server.address().port);
  async function until(predicate,label){
    const end=Date.now()+4000;
    while(Date.now()<end){if(await predicate())return;await wait(20);}
    assert.fail(label);
  }
  const text=id=>evaluate('document.getElementById('+JSON.stringify(id)+').textContent');
  const click=id=>evaluate('document.getElementById('+JSON.stringify(id)+').click()');
  const checked=()=>evaluate('document.querySelector("[name=control-device]:checked")?.value');
  const pixel=()=>evaluate('document.querySelector("#preview-image canvas")?.getContext("2d").getImageData(0,0,1,1).data[0]');
  const poll=async()=>{
    await until(async()=>!await evaluate('state.polling'),'previous state read finished');
    await call('Runtime.evaluate',{expression:'poll()',awaitPromise:true});
  };
  await until(async()=>await pixel()===226,'initial screen');
  assert.ok(reads.includes(8));assert.equal(await checked(),a);
  assert.equal(await text('board-state'),'小屏已连接 · USB');
  assert.match(await text('device-list'),/COM9.*同步中/s);
  await click('next-page');
  await until(()=>actions.some(([p])=>p==='/api/screen-control'),'page navigation');
  assert.deepEqual(actions.find(([p])=>p==='/api/screen-control')[1],{
    target:{...data.connection},deviceId:a,controlEpoch:8,generation:4,action:'page',page:1});
  data.status.connected=false;data.status.display=null;data.status.connectionState='disconnected';await poll();
  assert.equal(await text('link-alert-title'),'小屏已断开连接');
  assert.equal(await text('service-text'),'电脑服务在线');
  assert.equal(await evaluate('document.querySelector("#link-alert").hidden'),false);
  assert.match(await text('preview-state'),/小屏已断开/);
  assert.equal(await evaluate('document.getElementById("next-page").disabled'),true);
  data.status.connectionState='switching';data.connection.mode='wifi';data.controlEpoch++;await poll();
  assert.equal(await text('link-alert-title'),'正在切换连接');
  data.status.connected=true;data.status.connectionState='connected';data.status.display={mirror:4,current:true,surface:'data',paints:7};await poll();
  assert.equal(await text('board-state'),'小屏已连接 · Wi-Fi');
  assert.equal(await evaluate('document.querySelector("#link-alert").hidden'),true);
  assert.equal(await checked(),a);
  data.connection.mode='usb';data.controlEpoch++;await poll();
  assert.equal(await text('board-state'),'小屏已连接 · USB');
  assert.ok(!actions.some(([p])=>p==='/api/wifi-scan'),'the layout page did not start provisioning scans');
  await click('tab-connection');
  assert.deepEqual(await evaluate(`["device-list","manual-target-heading","provision-heading","data-mode","provision-port","wifi-networks","wifi-password"].map(id=>!!document.getElementById(id).getClientRects().length)`),Array(7).fill(true));
  assert.equal(await evaluate('document.querySelector("#connection-view details.provision, #manual-target summary")'),null);
  await until(()=>actions.some(([p,body])=>p==='/api/wifi-scan' && body.deviceId===a),'scanned on entering the connection page');
  await until(async()=>await evaluate('document.querySelector("#wifi-networks").options.length')===3,'nearby networks ready');
  await evaluate(`
    const networks=document.getElementById("wifi-networks"), pwd=document.getElementById("wifi-password");
    const ssid=document.getElementById("wifi-ssid");
    networks.selectedIndex=networks.options.length-1; networks.dispatchEvent(new Event("change"));
    ssid.value="Fixture hidden Wi-Fi"; pwd.value="fake-passphrase"; pwd.focus();
  `);
  data.devices[0].usbPresent=false;
  await poll();
  assert.deepEqual(await evaluate('[pwd===document.activeElement,pwd.type,pwd.value,ssid.value,document.getElementById("scan-wifi").disabled,document.getElementById("provision-button").disabled]'),
    [true,'password','fake-passphrase','Fixture hidden Wi-Fi',true,true]);
  data.devices[0].usbPresent=true;data.devices[0].port='COM12';
  await poll();
  assert.deepEqual(await evaluate('[pwd===document.activeElement,document.getElementById("provision-port").value,pwd.value,ssid.value]'),
    [true,'COM12','fake-passphrase','Fixture hidden Wi-Fi']);
  await until(()=>actions.some(([p,body])=>p==='/api/wifi-scan' && body.port==='COM12'),'one scan after same board reconnects');
  await until(()=>evaluate('!document.getElementById("provision-button").disabled'),'ready to submit fixture credentials');
  await click('provision-button');
  await until(()=>actions.some(([p])=>p==='/api/provision'),'fixture provisioning request');
  assert.deepEqual(actions.find(([p])=>p==='/api/provision')[1],{
    deviceId:a,controlEpoch:10,port:'COM12',ssid:'Fixture hidden Wi-Fi',password:'fake-passphrase'
  });
  await until(()=>evaluate('!state.provisioning && !pwd.value'),'clear the delivered password');
  await evaluate('pwd.value="another-fixture-password"');
  await evaluate(`
    const mode=document.getElementById("data-mode"); mode.value="wifi"; mode.dispatchEvent(new Event("change"));
    const address=document.getElementById("data-host"); address.value="192.168.2.120"; address.dispatchEvent(new Event("input")); address.focus();
  `);
  data.autoDiscoverUsb=true;
  await poll();
  assert.deepEqual(await evaluate('[address===document.activeElement, address===document.getElementById("data-host"),address.value]'),
    [true,true,'192.168.2.120']);
  assert.equal(actions.filter(([p,body])=>p==='/api/wifi-scan' && body.port==='COM12').length,1);
  // Simulate a different board claiming the same COM on a new selection.
  data.devices[0].usbPresent=false;data.devices[0].mode='wifi';data.devices[1].port='COM8';
  await evaluate('document.querySelector("[value=cafe00000202]").click()');
  await until(async()=>await checked()===b && await evaluate('!state.routePending'),'only B is selected');
  assert.equal(await evaluate('document.querySelectorAll("[name=control-device]:checked").length'),1);
  assert.equal(await evaluate('document.querySelector("#provision-port").value'),'COM8');
  assert.deepEqual(await evaluate('[pwd.value,ssid.value]'),['',''],'a different board must not inherit credentials');
  await click('tab-layout');
  await evaluate('const bright=document.querySelector("#device-brightness");bright.value=80;bright.dispatchEvent(new Event("change"));');
  await until(()=>actions.some(([p])=>p==='/api/display-settings'),'display settings on B');
  const setting=actions.find(([p])=>p==='/api/display-settings')[1];
  assert.equal(setting.deviceId,b);assert.equal(setting.controlEpoch,11);assert.equal(setting.generation,4);
  await until(async()=>await pixel()===255,'cached pixels from A cleared even with the same port and generation');
  assert.ok(reads.includes(11));
});
