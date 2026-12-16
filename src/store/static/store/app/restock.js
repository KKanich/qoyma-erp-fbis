// Refresh the manager badge without reloading an open register or transfer form.
(() => {
  const badge = document.querySelector('[data-restock-url]');
  if (!badge) return;
  const count = badge.querySelector('span');
  let pending = false;
  async function refresh() {
    if (document.hidden || pending) return;
    pending = true;
    try {
      const response = await fetch(badge.dataset.restockUrl, {cache: 'no-store'});
      if (!response.ok || response.redirected) return;
      const {restock_count: value} = await response.json();
      if (Number.isInteger(value) && value >= 0) {
        count.textContent = String(value);
        badge.hidden = value === 0;
      }
    } catch {
      // Keep the last known count if the network is temporarily unavailable.
    } finally {
      pending = false;
    }
  }
  if (!count.textContent.trim()) refresh();
  document.addEventListener('visibilitychange', refresh);
  window.addEventListener('pageshow', event => { if (event.persisted) refresh(); });
  setInterval(refresh, 60000);
})();
