document.querySelectorAll('[data-query]').forEach(button => {
  button.addEventListener('click', () => {
    const input = document.getElementById('query');
    input.value = button.dataset.query;
    input.focus();
  });
});
document.querySelectorAll('[data-print]').forEach(button => button.addEventListener('click', () => window.print()));
if (document.querySelector('[data-refresh]')) {
  setInterval(async () => {
    if (document.hidden) return;
    try {
      const response = await fetch('/api/v1/shipments/', {headers: {'Accept': 'application/json'}});
      if (!response.ok || !response.headers.get('content-type')?.includes('application/json')) return;
      const data = await response.json();
      document.querySelectorAll('[data-stat]').forEach(element => {
        element.textContent = String(data.stats[element.dataset.stat]);
      });
      document.querySelector('[data-refresh]').textContent = `Counts updated at ${new Date().toLocaleTimeString()}. Reload for the latest shipment list and activity.`;
    } catch { document.querySelector('[data-refresh]').textContent = 'Live refresh unavailable. Reload to retry.'; }
  }, 30000);
}
