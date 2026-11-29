document.querySelectorAll('[data-query]').forEach(button => {
  button.addEventListener('click', () => {
    const input = document.getElementById('query');
    input.value = button.dataset.query;
    input.focus();
  });
});
document.querySelectorAll('[data-print]').forEach(button => button.addEventListener('click', () => window.print()));
if (document.querySelector('[data-refresh]') && !document.querySelector('[data-operations-live]')) {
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
const workspaceNav = document.getElementById('workspace-navigation');
const menuButton = workspaceNav?.querySelector('.mobile-menu');
if (menuButton) {
  workspaceNav.dataset.collapsible = 'true';
  const setMenu = open => {
    workspaceNav.dataset.open = String(open);
    menuButton.setAttribute('aria-expanded', String(open));
  };
  menuButton.addEventListener('click', () => setMenu(workspaceNav.dataset.open !== 'true'));
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && workspaceNav.dataset.open === 'true') {
      setMenu(false); menuButton.focus();
    }
  });
}
