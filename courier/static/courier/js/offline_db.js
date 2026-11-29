/* IndexedDB Offline Queue for Driver confirmations, photos, and signatures */
// Keep pending actions isolated by authenticated actor, never replay as another user.
const ACTOR_ID = document.querySelector("[data-actor-id]")?.dataset.actorId;
const DB_NAME = 'pravah_courier_offline_' + (ACTOR_ID || 'signed_out');
const STORE = "pending_actions";

function openOfflineDb() {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, 1);
    req.onupgradeneeded = () => {
      const db = req.result;
      if (!db.objectStoreNames.contains(STORE)) {
        db.createObjectStore(STORE, { keyPath: "client_event_id" });
      }
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

window.OfflineQueue = {
  async enqueue(endpoint, body) {
    if (!ACTOR_ID) throw new Error("Sign in before queueing delivery actions.");
    const client_event_id = body.client_event_id || ("evt_" + Date.now() + "_" + Math.random().toString(36).slice(2, 8));
    const item = {
      client_event_id,
      endpoint,
      actor_id: ACTOR_ID,
      body: {
        ...body,
        client_event_id,
        scanned_at: body.scanned_at || new Date().toISOString(),
        is_offline_sync: true
      },
      queued_at: new Date().toISOString()
    };
    const db = await openOfflineDb();
    await new Promise((res, rej) => {
      const tx = db.transaction(STORE, "readwrite");
      tx.objectStore(STORE).put(item);
      tx.oncomplete = () => res();
      tx.onerror = () => rej(tx.error);
    });
    window.dispatchEvent(new CustomEvent("offline-queue-changed"));
    return item;
  },

  async list() {
    const db = await openOfflineDb();
    return new Promise((res, rej) => {
      const tx = db.transaction(STORE, "readonly");
      const req = tx.objectStore(STORE).getAll();
      req.onsuccess = () => res(req.result || []);
      req.onerror = () => rej(req.error);
    });
  },

  async remove(client_event_id) {
    const db = await openOfflineDb();
    await new Promise((res, rej) => {
      const tx = db.transaction(STORE, "readwrite");
      tx.objectStore(STORE).delete(client_event_id);
      tx.oncomplete = () => res();
      tx.onerror = () => rej(tx.error);
    });
    window.dispatchEvent(new CustomEvent("offline-queue-changed"));
  },

  async syncAll() {
    if (!ACTOR_ID || !navigator.onLine) return { synced: 0, remaining: (await this.list()).length };
    const me = await fetch('/api/v1/auth/me').then(response => response.json());
    if (!me.authenticated || String(me.user.id) !== ACTOR_ID) {
      return {synced: 0, remaining: (await this.list()).length};
    }
    const items = await this.list();
    let synced = 0;
    for (const item of items) {
      try {
        const resp = await fetch(item.endpoint, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(item.body)
        });
        const result = await resp.json().catch(() => ({}));
        if (resp.ok && (result.ok === true || result.duplicate === true)) {
          await this.remove(item.client_event_id);
          synced += 1;
        }
      } catch (_) {
        break;
      }
    }
    return { synced, remaining: (await this.list()).length };
  }
};

window.addEventListener("online", () => {
  window.OfflineQueue.syncAll();
});
