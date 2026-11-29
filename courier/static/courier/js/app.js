/* Shared PWA helpers: SW registration, large-text toggle, language toggle, offline badge */

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch(() => {});
}

window.toggleLargeText = function() {
  document.body.classList.toggle("large-text");
  document.documentElement.style.fontSize = document.body.classList.contains("large-text") ? "18px" : "";
  localStorage.setItem("swiftscan_large_text", document.body.classList.contains("large-text") ? "1" : "0");
};

if (localStorage.getItem("swiftscan_large_text") === "1") {
  document.body.classList.add("large-text");
  document.documentElement.style.fontSize = "18px";
}

window.switchLanguage = async function(lang) {
  localStorage.setItem("swiftscan_lang", lang);
  if (window.applyI18n) window.applyI18n(lang);
  try {
    await fetch("/api/v1/auth/language", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ lang })
    });
  } catch (_) {}
};

window.apiJson = async function(url, options = {}) {
  const resp = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new Error(data.detail || data.message || ("HTTP " + resp.status));
  }
  return data;
};

window.getOptionalGps = function() {
  return new Promise((resolve) => {
    if (!navigator.geolocation) return resolve(null);
    navigator.geolocation.getCurrentPosition(
      (pos) => resolve({ lat: pos.coords.latitude, lng: pos.coords.longitude }),
      () => resolve(null),
      { enableHighAccuracy: false, timeout: 1500, maximumAge: 60000 }
    );
  });
};

window.refreshOfflineBadge = async function() {
  const el = document.getElementById("offline-badge");
  if (!el || !window.OfflineQueue) return;
  const items = await window.OfflineQueue.list();
  el.textContent = navigator.onLine
    ? (items.length ? `Syncing (${items.length})` : "Online")
    : `Offline (${items.length} queued)`;
};

window.addEventListener("offline-queue-changed", window.refreshOfflineBadge);
window.addEventListener("online", window.refreshOfflineBadge);
window.addEventListener("offline", window.refreshOfflineBadge);
document.addEventListener("DOMContentLoaded", window.refreshOfflineBadge);
