// Lets the same page run in the Tauri app: stands in for Qt's QWebChannel bridge.
// Inside the Qt app (no window.__TAURI__) it does nothing and the real QWebChannel is used.
(function () {
  const T = window.__TAURI__;
  if (!T) return;
  const inv = T.core.invoke;
  const win = T.webviewWindow.getCurrentWebviewWindow();
  const sig = () => {
    const fns = [];
    return { connect: (f) => fns.push(f), fire: (...a) => fns.forEach((f) => f(...a)) };
  };
  const reply = sig(), event = sig(), state = sig();
  const ready = Promise.all([
    win.listen("amrit://reply", (e) => reply.fire(e.payload.rid, JSON.stringify(e.payload.msg))),
    win.listen("amrit://event", (e) => event.fire(JSON.stringify(e.payload))),
    win.listen("amrit://state", (e) => state.fire(JSON.stringify(e.payload))),
  ]);
  const bridge = {
    reply, event, state,
    request: (id, method, params) => inv("request", { rid: String(id), method, params }),
    backlog: (cb) => inv("backlog").then((v) => cb(JSON.stringify(v))),
    openUrl: (url) => inv("open_url", { url }),
    googleLogin: () => inv("google_login"),
    sysStats: (cb) => inv("sys_stats").then(cb),
    setupState: (cb) => inv("setup_state").then(cb),
    vaultAdd: (id, category) => inv("vault_add", { rid: String(id), category: category || "" }),
    openVault: (id, itemId) => inv("open_vault", { rid: String(id), itemId: String(itemId ?? id) }),
  };
  window.qt = { webChannelTransport: {} };
  // wait for the listeners so no early reply is missed
  window.QWebChannel = function (_t, cb) { ready.then(() => cb({ objects: { amrit: bridge } })); };
})();
