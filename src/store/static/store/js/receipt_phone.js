(() => {
    'use strict';
    const panel = document.getElementById('phone-pairing');
    if (!panel || !window.qoymaScanBarcode) return;
    const connect = document.getElementById('phone-connect');
    const disconnect = document.getElementById('phone-disconnect');
    const status = document.getElementById('phone-status');
    const details = document.getElementById('phone-pair-details');
    const link = document.getElementById('phone-link');
    const qr = document.getElementById('phone-qr');
    const showLink = document.getElementById('phone-show-qr');
    const form = panel.closest('form');
    const csrf = form.querySelector('[name=csrfmiddlewaretoken]').value;
    let session = null;
    let connecting = false;
    let attempt = 0;

    async function post(url, data = {}) {
        const controller = new AbortController();
        const timeout = setTimeout(() => controller.abort(), 8000);
        try {
            const response = await fetch(url, {method: 'POST', credentials: 'same-origin',
                headers: {'Content-Type': 'application/json', 'X-CSRFToken': csrf},
                body: JSON.stringify(data), signal: controller.signal});
            const body = await response.json().catch(() => ({}));
            if (!response.ok) {
                throw Object.assign(new Error(body.error || gettext('Connection error.')), {status: response.status});
            }
            return body;
        } finally {
            clearTimeout(timeout);
        }
    }

    function endSession(current) {
        const data = new FormData();
        data.append('csrfmiddlewaretoken', csrf);
        fetch(current.close_url, {method: 'POST', body: data, keepalive: true}).catch(() => {});
    }

    function setDetails(visible) {
        details.hidden = !visible;
        showLink.setAttribute('aria-expanded', String(visible));
        showLink.textContent = visible ? gettext('Hide pairing link') : gettext('Show pairing link');
    }

    showLink.addEventListener('click', () => setDetails(details.hidden));

    function close() {
        attempt += 1;
        if (session) {
            clearTimeout(session.timer);
            endSession(session);
        }
        session = null;
        setDetails(false);
        showLink.hidden = true;
        disconnect.hidden = true;
        qr.removeAttribute('src');
        connect.disabled = connecting;
    }

    async function poll(current) {
        if (session !== current || current.polling) return;
        clearTimeout(current.timer);
        current.polling = true;
        try {
            const data = await post(current.poll_url);
            if (session !== current) return;
            if (current.interrupted) status.textContent = gettext('Connection restored.');
            current.interrupted = false;
            if (!current.phoneConnected && data.phone_connected) {
                current.phoneConnected = true;
                setDetails(false);
                showLink.hidden = false;
                status.textContent = gettext('Phone connected. Scan products with the phone.');
            }
            for (const event of data.events) {
                if (!current.handled.has(event.id)) {
                    const result = await window.qoymaScanBarcode(event.barcode, () => session === current);
                    if (session !== current) return;
                    // Keep the result until an acknowledgement succeeds so retries never add twice.
                    current.handled.set(event.id, result);
                }
                const result = current.handled.get(event.id);
                await post(current.ack_url, {id: event.id, ...result});
                if (session !== current) return;
                current.handled.delete(event.id);
                status.textContent = result.message;
            }
        } catch (error) {
            if (session !== current) return;
            if ([401, 403, 404, 410].includes(error.status)) {
                close();
                status.textContent = error.status === 404 ? gettext('The session has ended. Connect the phone again.') : error.message;
                return;
            }
            current.interrupted = true;
            status.textContent = gettext('Connection lost. Reconnecting…');
        } finally {
            current.polling = false;
            if (session === current) current.timer = setTimeout(() => poll(current), 1000);
        }
    }

    connect.addEventListener('click', async () => {
        if (connecting || session) return;
        const started = ++attempt;
        connecting = true;
        connect.disabled = true;
        status.textContent = gettext('Creating a pairing link…');
        try {
            const data = await post(panel.dataset.createUrl, {receipt_id: panel.dataset.receiptId || null});
            if (attempt !== started) {
                endSession(data);
                return;
            }
            session = {...data, handled: new Map()};
            link.href = data.phone_url;
            link.textContent = data.phone_url;
            qr.hidden = !data.phone_ready;
            if (data.phone_ready) qr.src = data.qr_url;
            setDetails(true);
            disconnect.hidden = false;
            status.textContent = data.phone_ready
                ? gettext('Scan the QR code and sign in with the same account.')
                : gettext('Camera scanning requires an HTTPS address your phone can reach. Follow the scanner setup instructions in the README.');
            poll(session);
        } catch (error) {
            if (attempt === started) status.textContent = error.status ? error.message : gettext('Could not connect your phone. Try again.');
        } finally {
            connecting = false;
            connect.disabled = Boolean(session);
        }
    });

    disconnect.addEventListener('click', () => {
        close();
        status.textContent = gettext('Phone disconnected.');
    });
    const resume = () => { if (session && !document.hidden) poll(session); };
    document.addEventListener('visibilitychange', resume);
    window.addEventListener('online', resume);
    window.addEventListener('pagehide', close);
    window.addEventListener('pageshow', event => {
        if (event.persisted) status.textContent = gettext('Reconnect your phone to resume scanning.');
    });
    form.addEventListener('submit', close);
})();
