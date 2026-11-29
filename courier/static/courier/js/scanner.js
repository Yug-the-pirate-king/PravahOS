/* Optional HTTPS BarcodeDetector camera scanner + Bluetooth/USB keyboard-wedge bulk scanner */

window.playBeep = function(ok = true) {
  try {
    const ctx = new (window.AudioContext || window.webkitAudioContext)();
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = "sine";
    osc.frequency.value = ok ? 880 : 240;
    gain.gain.value = 0.08;
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start();
    setTimeout(() => { osc.stop(); ctx.close(); }, ok ? 100 : 220);
  } catch (_) {}
  if (navigator.vibrate) navigator.vibrate(ok ? 40 : [80, 40, 80]);
};

window.startInPageCameraScanner = async function(videoEl, onDetected, onError) {
  if (!window.isSecureContext || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    onError("In-page camera requires HTTPS. Use your phone's native camera app or USB/Bluetooth keyboard scanner.");
    return null;
  }
  if (!("BarcodeDetector" in window)) {
    onError("Browser lacks BarcodeDetector API. Use native phone camera or manual/keyboard scanner input.");
    return null;
  }
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" } });
    videoEl.srcObject = stream;
    await videoEl.play();
    const detector = new window.BarcodeDetector({ formats: ["qr_code", "code_128"] });
    let active = true;
    let lastVal = "";
    let lastAt = 0;

    async function loop() {
      if (!active) return;
      try {
        const codes = await detector.detect(videoEl);
        if (codes.length > 0) {
          const val = codes[0].rawValue;
          const now = Date.now();
          if (val !== lastVal || now - lastAt > 2000) {
            lastVal = val;
            lastAt = now;
            window.playBeep(true);
            onDetected(val);
          }
        }
      } catch (_) {}
      requestAnimationFrame(loop);
    }
    requestAnimationFrame(loop);
    return () => {
      active = false;
      stream.getTracks().forEach((t) => t.stop());
    };
  } catch (err) {
    onError("Camera permission denied or unavailable: " + err.message);
    return null;
  }
};
