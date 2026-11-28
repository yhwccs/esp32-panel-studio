(() => {
  const stage = document.querySelector(".preview-stage");
  if (!stage) return;
  const frame = stage.querySelector(".device-frame");
  const screen = frame.querySelector("#screen");
  let pending = false;

  function horizontalInsets(box) {
    const css = getComputedStyle(box);
    return parseFloat(css.paddingLeft) + parseFloat(css.paddingRight) +
      parseFloat(css.borderLeftWidth) + parseFloat(css.borderRightWidth);
  }

  function fit() {
    pending = false;
    const dpr = window.devicePixelRatio || 1;
    const landscape = frame.classList.contains("landscape");
    const width = landscape ? 448 : 368, height = landscape ? 368 : 448;
    const room = stage.getBoundingClientRect().width - horizontalInsets(stage) - horizontalInsets(frame);
    if (room <= 0) return; // Hidden tab
    const available = Math.min(room*dpr, width*Math.max(1, Math.floor(dpr)));
    const scale = Math.floor(available/width);
    // Both OLED orientations have 16 groups of 23 × 28 (or 28 × 23)
    // pixels. Retain the exact aspect ratio even below native resolution.
    const groups = available*16/width;
    const units = scale >= 1 ? scale*16 : Math.floor(groups) || groups;
    frame.style.setProperty("--panel-width", (width*units/16/dpr) + "px");
    frame.style.setProperty("--panel-height", (height*units/16/dpr) + "px");
    frame.dataset.pixelGrid = scale >= 1 ? "native" : "fit";

    // Align the canvas, its gesture overlay and their shared hit rectangle.
    // Relative positioning keeps them in the same untransformed paint layer.
    const bounds = screen.getBoundingClientRect();
    const css = getComputedStyle(frame);
    const x = bounds.left - parseFloat(css.left), y = bounds.top - parseFloat(css.top);
    // Windows uses quarter-DIP scale increments. Where practical align the
    // origin to both Blink's CSS paint bounds and the monitor's pixel grid.
    const step = [1,2,4].find(n => Math.abs(n*dpr-Math.round(n*dpr)) < .00001) || 1/dpr;
    frame.style.setProperty("--panel-snap-x", (Math.round(x/step)*step - x) + "px");
    frame.style.setProperty("--panel-snap-y", (Math.round(y/step)*step - y) + "px");
  }

  function schedule() {
    if (!pending) {
      pending = true;
      requestAnimationFrame(fit);
    }
  }

  function watchMonitor() {
    const resolution = matchMedia("(resolution: " + devicePixelRatio + "dppx)");
    resolution.addEventListener("change", () => { watchMonitor(); schedule(); }, {once:true});
  }

  const resize = new ResizeObserver(schedule);
  resize.observe(stage);
  const options = stage.parentElement.querySelector(".preview-options");
  if (options) resize.observe(options);
  new MutationObserver(schedule).observe(frame, {attributes:true, attributeFilter:["class"]});
  window.addEventListener("resize", schedule);
  window.addEventListener("scroll", schedule, {passive:true});
  watchMonitor();
  fit();
})();
