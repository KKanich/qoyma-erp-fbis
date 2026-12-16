(() => {
    'use strict';
    const root = document.getElementById('phone-scanner');
    const message = document.getElementById('scan-message');
    const start = document.getElementById('camera-start');
    const stop = document.getElementById('camera-stop');
    const retry = document.getElementById('scan-retry');
    const manualForm = document.getElementById('manual-entry');
    const manual = document.getElementById('manual-send');
    const manualCode = document.getElementById('manual-code');
    const csrf = root.querySelector('[name=csrfmiddlewaretoken]').value;
    const video = document.getElementById('camera-preview');
    const viewfinder = video.closest('.viewfinder');
    const cameraStatus = document.getElementById('scan-stats');
    const cameraPicker = document.getElementById('camera-picker');
    const cameraDevice = document.getElementById('camera-device');
    const media = navigator.mediaDevices;
    const frameTimeout = 8000;
    const repeatGap = 1500;
    const expectedDecodeErrors = ['NotFoundException', 'ChecksumException', 'FormatException'];
    let camera = null, reader = null, canvas = null, context = null;
    let pending = null, busy = false, sessionEnded = false;
    let lastCode = null, lastSeenAt = 0;

    function createReader() {
        // ZXing's UMD bundle does not export DecodeHintType: 2 = POSSIBLE_FORMATS, 3 = TRY_HARDER.
        const hints = new Map([[2, [ZXingBrowser.BarcodeFormat.EAN_13]], [3, true]]);
        return new ZXingBrowser.BrowserMultiFormatOneDReader(hints);
    }

    function stopCamera(status = '') {
        const current = camera;
        camera = null;
        clearTimeout(current?.timer);
        current?.stream?.getTracks().forEach(track => track.stop());
        video.srcObject = null;
        viewfinder.hidden = true;
        stop.hidden = true;
        start.disabled = sessionEnded;
        cameraDevice.disabled = sessionEnded;
        cameraStatus.textContent = status;
    }

    function waitForFrames(current) {
        return new Promise((resolve, reject) => {
            const deadline = performance.now() + frameTimeout;
            (function check() {
                if (camera !== current) return resolve();
                if (video.videoWidth > 0 && video.readyState >= 2 && !video.paused) return resolve();
                if (performance.now() > deadline) return reject({name: 'NoFramesError'});
                setTimeout(check, 100);
            })();
        });
    }

    function decodeFrame(current) {
        const scale = Math.min(1, 1600 / Math.max(video.videoWidth, video.videoHeight));
        const width = Math.round(video.videoWidth * scale);
        const height = Math.round(video.videoHeight * scale);
        // Try both orientations. The bundled reader's automatic rotation does not handle canvas input.
        const rotate = current.rotate;
        current.rotate = !rotate;
        const canvasWidth = rotate ? height : width;
        const canvasHeight = rotate ? width : height;
        if (canvas.width !== canvasWidth) canvas.width = canvasWidth;
        if (canvas.height !== canvasHeight) canvas.height = canvasHeight;
        if (rotate) context.setTransform(0, -1, 1, 0, 0, width);
        else context.setTransform(1, 0, 0, 1, 0, 0);
        context.drawImage(video, 0, 0, width, height);
        const result = reader.decodeFromCanvas(canvas);
        if (result) captured(result.getText());
    }

    function scanFrame(current) {
        if (camera !== current) return;
        try {
            if (!video.paused && video.readyState >= 2 && video.videoWidth && video.currentTime !== current.lastTime) {
                current.lastTime = video.currentTime;
                current.lastFrameAt = performance.now();
                decodeFrame(current);
            } else if (performance.now() - current.lastFrameAt > frameTimeout) {
                stopCamera(cameraError({name: 'NoFramesError'}));
                return;
            }
        } catch (error) {
            if (!expectedDecodeErrors.includes(error.getKind?.()) && error.name !== 'InvalidStateError') {
                stopCamera(gettext('The scanner couldn’t read the camera feed. Restart the camera or enter the barcode manually.'));
                return;
            }
        }
        current.timer = setTimeout(() => scanFrame(current), 250);
    }

    function cameraError(error) {
        const reasons = {
            NotAllowedError: gettext('Camera access was denied. Allow it in your browser’s site settings and try again.'),
            NotFoundError: gettext('No camera was found. Connect a camera or enter the barcode manually.'),
            NotReadableError: gettext('The camera may be in use. Close other apps using it and try again.'),
            NoFramesError: gettext('The camera stopped sending video. Restart it or choose another camera.'),
        };
        return reasons[error.name] || gettext('The camera could not start. Try again or enter the barcode manually.');
    }

    async function updateCameras(current, deviceId) {
        if (!media.enumerateDevices) return;
        try {
            const devices = await media.enumerateDevices();
            if (camera !== current) return;
            const inputs = devices.filter(device => device.kind === 'videoinput' && device.deviceId);
            const options = inputs.map((device, index) => new Option(device.label ||
                interpolate(gettext('Camera %(number)s'), {number: index + 1}, true), device.deviceId));
            cameraDevice.replaceChildren(new Option(gettext('Automatic'), ''), ...options);
            cameraDevice.value = inputs.some(device => device.deviceId === deviceId) ? deviceId : '';
            cameraPicker.hidden = inputs.length < 2;
        } catch {
            // Scanning still works when the browser does not expose a camera list.
        }
    }

    async function startCamera(deviceId) {
        if (sessionEnded || camera || document.hidden) return;
        if (!window.isSecureContext) {
            cameraStatus.textContent = gettext('Open the scanner over HTTPS to use the camera, or enter the barcode manually.');
            return;
        }
        if (!media?.getUserMedia) {
            cameraStatus.textContent = gettext('Camera access is unavailable in this browser. Enter the barcode manually.');
            return;
        }
        if (!window.ZXingBrowser) {
            cameraStatus.textContent = gettext('The scanner couldn’t load. Refresh the page or enter the barcode manually.');
            return;
        }
        const current = {stream: null, timer: null, rotate: false, lastTime: null, lastFrameAt: 0};
        camera = current;
        start.disabled = true;
        stop.hidden = false;
        cameraStatus.textContent = gettext('Starting the camera…');
        try {
            reader ||= createReader();
            canvas ||= document.createElement('canvas');
            context ||= canvas.getContext('2d', {willReadFrequently: true});
            if (!context) throw new Error('Canvas unavailable');
            const videoOptions = {width: {ideal: 1920}, height: {ideal: 1080}};
            if (deviceId) videoOptions.deviceId = {exact: deviceId};
            else videoOptions.facingMode = {ideal: 'environment'};
            const stream = await media.getUserMedia({audio: false, video: videoOptions}).catch(error => {
                if (camera !== current || !['NotFoundError', 'OverconstrainedError'].includes(error.name)) throw error;
                return media.getUserMedia({audio: false, video: true});
            });
            if (camera !== current) {
                stream.getTracks().forEach(track => track.stop());
                return;
            }
            current.stream = stream;
            const track = stream.getVideoTracks()[0];
            track.addEventListener('ended', () => {
                if (camera === current) stopCamera(gettext('The camera disconnected. Restart it or enter the barcode manually.'));
            });
            enableAutofocus(track);
            viewfinder.hidden = false;
            video.srcObject = stream;
            await Promise.all([video.play(), waitForFrames(current)]);
            if (camera !== current) return;
            cameraStatus.textContent = gettext('Line up the barcode with the red line.');
            current.lastFrameAt = performance.now();
            updateCameras(current, track.getSettings?.()?.deviceId);
            scanFrame(current);
        } catch (error) {
            if (camera === current) stopCamera(cameraError(error));
        }
    }

    async function enableAutofocus(track) {
        try {
            if (track.getCapabilities?.()?.focusMode?.includes('continuous')) {
                await track.applyConstraints({...track.getConstraints?.(), advanced: [{focusMode: 'continuous'}]});
            }
        } catch {
            // Autofocus controls are optional.
        }
    }
    // Use separate sounds for accepted and rejected scans. Some browsers require a tap to play them.
    function wav(tones) {
        const rate = 22050, samples = [];
        for (const [freq, ms] of tones) {
            const n = Math.round(rate * ms / 1000);
            for (let i = 0; i < n; i++) {
                const env = Math.min(1, i / 200, (n - i) / 400); // soft attack/release, no clicks
                samples.push(freq ? Math.sin(2 * Math.PI * freq * i / rate) * env * 0.6 : 0);
            }
        }
        const buffer = new ArrayBuffer(44 + samples.length * 2), view = new DataView(buffer);
        const text = (offset, s) => [...s].forEach((ch, i) => view.setUint8(offset + i, ch.charCodeAt(0)));
        text(0, 'RIFF'); view.setUint32(4, 36 + samples.length * 2, true); text(8, 'WAVE');
        text(12, 'fmt '); view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true);
        view.setUint32(24, rate, true); view.setUint32(28, rate * 2, true); view.setUint16(32, 2, true); view.setUint16(34, 16, true);
        text(36, 'data'); view.setUint32(40, samples.length * 2, true);
        samples.forEach((s, i) => view.setInt16(44 + i * 2, s * 0x7fff, true));
        return URL.createObjectURL(new Blob([buffer], {type: 'audio/wav'}));
    }
    const sounds = {
        ok: new Audio(wav([[1046, 90], [0, 30], [1568, 160]])),   // bright two-note "done"
        error: new Audio(wav([[330, 180], [0, 60], [247, 260]])),  // low two-note "no"
    };
    let soundUnlocked = false;
    function unlockSound() {
        if (soundUnlocked) return;
        soundUnlocked = true;
        for (const audio of Object.values(sounds)) {
            audio.muted = true;
            audio.play().then(() => { audio.pause(); audio.currentTime = 0; audio.muted = false; })
                .catch(() => { audio.muted = false; soundUnlocked = false; });
        }
    }

    function report(text, kind) {
        message.textContent = text;
        message.classList.remove('ok', 'error');
        if (!kind) return;
        message.classList.add(kind);
        try {
            const audio = sounds[kind];
            audio.currentTime = 0;
            audio.play().catch(() => {});
            navigator.vibrate?.(kind === 'ok' ? 80 : [120, 80, 120]);
        } catch { /* Feedback is optional. */ }
    }

    const connectionError = gettext('The connection was interrupted. Check your connection and try again.');

    async function json(url, options) {
        const controller = new AbortController();
        const timeout = setTimeout(() => controller.abort(), 10000);
        try {
            const response = await fetch(url, {credentials: 'same-origin', signal: controller.signal, ...options});
            const data = await response.json().catch(() => null);
            const validEvent = ['applied', 'rejected'].includes(data?.status)
                || (data?.status === 'pending' && typeof data.status_url === 'string');
            if (!response.ok || !validEvent) {
                throw Object.assign(new Error(data?.error || connectionError), {
                    status: response.status, serverError: Boolean(data?.error),
                });
            }
            return data;
        } catch (error) {
            if (['AbortError', 'TypeError'].includes(error.name)) throw new Error(connectionError);
            throw error;
        } finally {
            clearTimeout(timeout);
        }
    }

    async function send() {
        if (!pending || busy) return;
        busy = true;
        retry.hidden = true;
        report(interpolate(gettext('Recognized %(barcode)s. Sending…'), {barcode: pending.barcode}, true));
        let submitting = true;
        try {
            let event = await json(root.dataset.submitUrl, {method: 'POST',
                headers: {'Content-Type': 'application/json', 'X-CSRFToken': csrf}, body: JSON.stringify(pending)});
            submitting = false;
            if (event.status === 'pending') report(gettext('Code sent. Waiting for confirmation…'));
            const deadline = performance.now() + 120000;
            let delay = 1000;
            while (event.status === 'pending') {
                if (performance.now() >= deadline) {
                    throw new Error(gettext('No confirmation. Open the POS or receiving tab and send again.'));
                }
                await new Promise(resolve => setTimeout(resolve, delay));
                event = await json(event.status_url);
                delay = Math.min(delay * 2, 5000);
            }
            const applied = event.status === 'applied';
            if (applied && manualCode.value.trim() === pending.barcode) manualCode.value = '';
            const statusText = applied
                ? (root.dataset.purpose === 'pos' ? gettext('✓ Added. %(message)s') : gettext('Added to receipt. %(message)s'))
                : gettext('✗ Not added: %(message)s');
            report(interpolate(statusText, {message: event.message}, true), applied ? 'ok' : 'error');
            pending = null;
        } catch (error) {
            if (error.status === 400 || (submitting && error.status === 404 && error.serverError)) {
                pending = null;
                report(error.message, 'error');
            } else if ([401, 403, 404, 410].includes(error.status)) {
                pending = null;
                sessionEnded = true;
                stopCamera();
                report(gettext('Connection lost. Log in as the same user as on the computer.'), 'error');
            } else {
                report(error.message, 'error');
                retry.hidden = false;
            }
        } finally {
            busy = false;
            manual.disabled = sessionEnded || Boolean(pending);
        }
    }

    function requestId() {
        if (crypto.randomUUID) return crypto.randomUUID();
        const bytes = crypto.getRandomValues(new Uint8Array(16));
        bytes[6] = (bytes[6] & 0x0f) | 0x40;
        bytes[8] = (bytes[8] & 0x3f) | 0x80;
        const hex = Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join('');
        return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
    }

    function captured(barcode, fromCamera = true) {
        const now = performance.now();
        if (fromCamera && barcode === lastCode && now - lastSeenAt < repeatGap) {
            lastSeenAt = now;
            return;
        }
        if (sessionEnded || pending || busy) return;
        if (!/^\d{13}$/.test(barcode)) {
            report(gettext('Only EAN-13 barcodes (13 digits) are supported.'), 'error');
            return;
        }
        lastCode = barcode;
        lastSeenAt = now;
        manual.disabled = true;
        pending = {barcode, request_id: requestId()};
        send();
    }

    start.addEventListener('click', () => {
        unlockSound();
        startCamera(cameraDevice.value);
    });
    stop.addEventListener('click', () => stopCamera(gettext('Camera stopped.')));
    cameraDevice.addEventListener('change', () => {
        if (!camera) return;
        stopCamera();
        startCamera(cameraDevice.value);
    });
    retry.addEventListener('click', send);
    manualForm.addEventListener('submit', event => {
        event.preventDefault();
        unlockSound();
        captured(manualCode.value.trim(), false);
    });
    document.addEventListener('visibilitychange', () => {
        if (document.hidden && camera) stopCamera(gettext('Camera stopped. Start it again to continue.'));
    });
    window.addEventListener('pagehide', () => { if (camera) stopCamera(); });
    start.disabled = false;
    manual.disabled = false;
})();
