const assert = require("node:assert/strict");
const {once} = require("node:events");
const {readFile} = require("node:fs/promises");
const {createServer} = require("node:http");
const path = require("node:path");
const {test} = require("node:test");
const {openEditor, chromeAvailable} = require("./editor_browser.cjs");

test("preview preserves OLED checkerboard pixels and gesture bounds across Windows display scales", {
  skip: !chromeAvailable && "Set CHROME_PATH for a Chromium raster test",
}, async t => {
  const files = new Map();
  for (const name of ["styles.css", "preview-pixels.css", "preview-pixels.js"]) {
    files.set("/"+name, await readFile(path.join(__dirname, "../desktop/static", name)));
  }
  const fixture = `<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
    <link rel=stylesheet href=/styles.css><link rel=stylesheet href=/preview-pixels.css>
    <style>.preview-stage { position: absolute; left: 13.275px; top: 17.3125px; width: 560px; padding: 16px; }</style>
    <main class="preview-stage"><div class="device-frame"><div id="screen" class="screen live-screen">
      <div id="preview-image"><canvas></canvas></div></div></div></main>
    <script>
    const stage=document.querySelector(".preview-stage"), frame=stage.querySelector(".device-frame");
    const panel=document.getElementById("screen"), picture=panel.querySelector("canvas");
    let lastTouch;
    panel.onpointerdown=e=>{
      const r=panel.getBoundingClientRect();
      lastTouch=[Math.floor((e.clientX-r.left)*picture.width/r.width), Math.floor((e.clientY-r.top)*picture.height/r.height)];
    };
    function setup(width, rotation) {
      stage.style.width=width+"px";
      frame.classList.toggle("landscape",rotation%180!==0);
      picture.width=rotation%180?448:368; picture.height=rotation%180?368:448;
      const context=picture.getContext("2d");
      const pixels=context.createImageData(picture.width,picture.height);
      for(let n=0;n<pixels.width*pixels.height;n++){
        const value=(n%pixels.width+Math.floor(n/pixels.width))%2?255:0;
        pixels.data.set([value,value,value,255],n*4);
      }
      context.putImageData(pixels,0,0);
    }
    function bounds(){
      const r=panel.getBoundingClientRect();
      return {x:r.x,y:r.y,width:r.width,height:r.height,grid:frame.dataset.pixelGrid};
    }
    </script><script src="/preview-pixels.js"></script>`;
  const http = createServer((req,res) => {
    res.setHeader("Content-Type", req.url.endsWith(".js")?"text/javascript":req.url.endsWith(".css")?"text/css":"text/html");
    res.end(files.get(req.url) || fixture);
  }).listen(0,"127.0.0.1");
  await once(http,"listening");
  t.after(()=>http.close());
  const {call,evaluate} = await openEditor(t,`http://127.0.0.1:${http.address().port}/`);

  for (const dpr of [1,1.25,1.5,2]) {
    await call("Emulation.setDeviceMetricsOverride", {width:850,height:720,deviceScaleFactor:dpr,mobile:false});
    for (const rotation of [0,90,180,270]) {
      for (const width of [560,260]) {
        await evaluate(`setup(${width},${rotation})`);
        await call("Runtime.evaluate", {expression:"new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))",awaitPromise:true});
        const r=await evaluate("bounds()");
        const w=rotation%180?448:368,h=rotation%180?368:448;
        const left=Math.round(r.x*dpr), top=Math.round(r.y*dpr);
        const dw=Math.round(r.width*dpr), dh=Math.round(r.height*dpr);
        assert.ok(Math.abs(r.x*dpr-left)<.04 && Math.abs(r.y*dpr-top)<.04,JSON.stringify({dpr,width,r}));
        assert.equal(dw*h, dh*w, "exact OLED aspect ratio");
        assert.ok(r.width+18 <= width-32+.1,"fits inside the stage including the case");
        if (width===560) {
          const repeat=Math.floor(dpr);
          assert.equal(r.grid,"native");
          assert.equal(dw,w*repeat);
          assert.equal(dh,h*repeat);
          const {data} = await call("Page.captureScreenshot",{format:"png",fromSurface:true});
          const check = await call("Runtime.evaluate", {awaitPromise:true,returnByValue:true,expression:`
            (async () => {
              const img = new Image();
              img.src = "data:image/png;base64,"+${JSON.stringify(data)};
              await img.decode();
              const cap = document.createElement("canvas");
              cap.width=${dw};cap.height=${dh};
              const ctx=cap.getContext("2d");
              ctx.drawImage(img,${left},${top},${dw},${dh},0,0,${dw},${dh});
              const values=ctx.getImageData(0,0,${dw},${dh}).data;
              let mismatches=0, first=[];
              for (let y=0;y<cap.height;y++) for (let x=0;x<cap.width;x++) {
                const expected=(Math.floor(x/${repeat})+Math.floor(y/${repeat}))%2?255:0;
                const i=4*(y*cap.width+x);
                if (values[i]!==expected || values[i+1]!==expected || values[i+2]!==expected) {
                  mismatches++;
                  if (first.length < 3) first.push([x,y,expected,...values.slice(i,i+3)]);
                }
              }
              return {mismatches,first,elem:picture.getBoundingClientRect().toJSON()};
            })()`});
          assert.equal(check.result.value.mismatches,0,JSON.stringify({dpr,rotation,width,r,...check.result.value}));
        }
        // A fractional DOM pointer position is valid even when the screen is
        // smaller than native and a single monitor pixel spans several OLED pixels.
        for (const [x,y] of [[0,0],[w-1,0],[0,h-1],[w-1,h-1]]) {
          const touch=await evaluate(`panel.dispatchEvent(new PointerEvent("pointerdown",{
            pointerType:"touch",clientX:${r.x+(x+.5)*r.width/w},clientY:${r.y+(y+.5)*r.height/h}
          })); lastTouch`);
          assert.deepEqual(touch,[x,y]);
        }
      }
    }
  }
});
