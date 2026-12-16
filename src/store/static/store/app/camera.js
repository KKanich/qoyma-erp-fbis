// Qoyma app camera scanner: EAN-13 from the back camera, ZXing decoding on a canvas.
// QoymaCamera.start(video, onCode, onStatus) / QoymaCamera.stop()
window.QoymaCamera = (() => {
  'use strict';
  const gettext = window.gettext || (s => s); // catalog from /jsi18n/ (English if missing)
  let scan = null;
  let timer = null, reader = null, canvas = null, ctx = null, frames = 0;
  let last = '', lastAt = 0;
  const GAP = 1500; // the same code is accepted again only after it left the frame this long

  function beep() {
    try {
      const a = new (window.AudioContext || window.webkitAudioContext)();
      const o = a.createOscillator(), g = a.createGain();
      o.frequency.value = 1200; g.gain.value = 0.15;
      o.connect(g); g.connect(a.destination);
      o.onended = () => a.close().catch(() => {});
      o.start(); o.stop(a.currentTime + 0.12);
    } catch (e) { /* sound is optional */ }
    if (navigator.vibrate) navigator.vibrate(60);
  }

  function stop() {
    clearTimeout(timer);
    timer = null;
    const current = scan;
    scan = null;
    if (current && current.stream) {
      current.stream.getTracks().forEach(track => track.stop());
      if (current.video.srcObject === current.stream) current.video.srcObject = null;
    }
  }

  function loop(current, onCode) {
    if (scan !== current) return;
    const video = current.video;
    frames += 1;
    try {
      const w = video.videoWidth, h = video.videoHeight;
      if (w && h && !document.hidden) {
        const scale = Math.min(1, 1280 / Math.max(w, h));
        const sw = Math.round(w * scale), sh = Math.round(h * scale);
        const rotate = frames % 2 === 1; // every other frame rotated: vertical barcodes work too
        const cw = rotate ? sh : sw, ch = rotate ? sw : sh;
        if (canvas.width !== cw || canvas.height !== ch) { canvas.width = cw; canvas.height = ch; }
        ctx.setTransform(1, 0, 0, 1, 0, 0);
        if (rotate) { ctx.translate(cw / 2, ch / 2); ctx.rotate(-Math.PI / 2); ctx.translate(-sw / 2, -sh / 2); }
        ctx.drawImage(video, 0, 0, sw, sh);
        const code = reader.decodeFromCanvas(canvas).getText();
        const now = Date.now();
        if (code === last && now - lastAt < GAP) { lastAt = now; }
        else if (/^\d{13}$/.test(code)) { last = code; lastAt = now; beep(); onCode(code); }
      }
    } catch (e) { /* no barcode in this frame */ }
    if (scan === current) timer = setTimeout(() => loop(current, onCode), 120);
  }

  async function start(video, onCode, onStatus) {
    const say = onStatus || (() => {});
    if (scan) return scan.started;
    if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) {
      say(gettext('The camera needs HTTPS (or localhost). Type or pick the product instead.'));
      return false;
    }
    if (!window.ZXingBrowser) { say(gettext('Camera library did not load. Reload the page.')); return false; }
    const current = {video, stream: null, started: false};
    scan = current;
    last = '';
    lastAt = 0;
    try {
      const hints = new Map([[2, [ZXingBrowser.BarcodeFormat.EAN_13]], [3, true]]);
      reader = reader || new ZXingBrowser.BrowserMultiFormatOneDReader(hints);
      canvas = canvas || document.createElement('canvas');
      ctx = ctx || canvas.getContext('2d', { willReadFrequently: true });
      const stream = await navigator.mediaDevices.getUserMedia({ audio: false, video: {
        facingMode: { ideal: 'environment' }, width: { ideal: 1280 }, height: { ideal: 720 } } });
      if (scan !== current) {
        stream.getTracks().forEach(track => track.stop());
        return false;
      }
      current.stream = stream;
      video.muted = true; video.playsInline = true; video.setAttribute('playsinline', '');
      video.srcObject = stream;
      await video.play();
      if (scan !== current) return false;
      current.started = true;
      say(gettext('Point the camera at a barcode'));
      loop(current, onCode);
      return true;
    } catch (e) {
      if (scan !== current) return false;
      stop();
      say(e && e.name === 'NotAllowedError' ? gettext('Camera permission denied.') : gettext('Could not start the camera.'));
      return false;
    }
  }

  document.addEventListener('visibilitychange', () => { if (document.hidden) stop(); });
  window.addEventListener('pagehide', stop);
  return { start, stop, isOn: () => scan !== null };
})();
