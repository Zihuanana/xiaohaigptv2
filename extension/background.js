/* XiaohaiGPT 网页助手 v2.0.0dev35 — MV3 service worker
 *
 * 1) Side Panel: clicking the toolbar action opens popup.html in the browser's
 *    side panel (Chrome/Edge Side Panel API). The manifest intentionally has NO
 *    action.default_popup, otherwise onClicked / openPanelOnActionClick cannot
 *    take effect.
 * 2) Badge: keeps the toolbar badge in sync with the LOCAL todo list
 *    (chrome.storage.local). Pending (not done) count is shown; 0 → no badge.
 *    No network requests and no data leaves the browser here.
 */

const TODOS_KEY = 'xh_todos';

async function enableSidePanelOnActionClick() {
  if (!chrome.sidePanel || typeof chrome.sidePanel.setPanelBehavior !== 'function') return;
  try {
    // Users gesture = clicking the action icon → open our side panel page.
    await chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true });
  } catch (e) {
    // Older Chromium / managed policy: fall through to the action.onClicked fallback below.
  }
}

async function refreshBadge() {
  try {
    const got = await chrome.storage.local.get([TODOS_KEY]);
    const todos = Array.isArray(got[TODOS_KEY]) ? got[TODOS_KEY] : [];
    const pending = todos.filter((t) => t && !t.done).length;

    await chrome.action.setBadgeText({ text: pending > 0 ? (pending > 99 ? '99+' : String(pending)) : '' });
    await chrome.action.setBadgeBackgroundColor({ color: '#2563eb' });
    if (typeof chrome.action.setBadgeTextColor === 'function') {
      try { await chrome.action.setBadgeTextColor({ color: '#ffffff' }); } catch (e) { /* older Chrome */ }
    }
    try {
      await chrome.action.setTitle({
        title: pending > 0 ? `XiaohaiGPT 网页助手 · ${pending} 条待办` : 'XiaohaiGPT 网页助手',
      });
    } catch (e) { /* non-fatal */ }
  } catch (e) {
    // Badge errors must never break the service worker.
  }
}

chrome.runtime.onInstalled.addListener(() => {
  enableSidePanelOnActionClick();
  refreshBadge();
});
chrome.runtime.onStartup.addListener(() => {
  enableSidePanelOnActionClick();
  refreshBadge();
});
chrome.storage.onChanged.addListener((changes, areaName) => {
  if (areaName === 'local' && changes && changes[TODOS_KEY]) refreshBadge();
});

// Safety net: action.onClicked only fires when openPanelOnActionClick is not active.
// sidePanel.open() must be called inside a user gesture — an action click qualifies.
if (chrome.action && chrome.action.onClicked && typeof chrome.action.onClicked.addListener === 'function') {
  chrome.action.onClicked.addListener((tab) => {
    if (!tab || tab.windowId == null || !chrome.sidePanel || typeof chrome.sidePanel.open !== 'function') return;
    try { chrome.sidePanel.open({ windowId: tab.windowId }).catch(() => {}); } catch (e) { /* ignore */ }
  });
}

// Chrome may start/restart the service worker independently of onInstalled, so set it here too.
enableSidePanelOnActionClick();
refreshBadge();

// dev20：网页端「对话管理栏」点 favicon 打开来源网页时会带 #xh_conv=<id> ——
// 这里把 id 放到 storage，侧栏（若开着）监听到后切换到该对话（「网页 + 插件」状态）。
try {
  if (chrome.tabs && chrome.tabs.onUpdated && chrome.tabs.onUpdated.addListener) {
    chrome.tabs.onUpdated.addListener((tabId, changeInfo, tab) => {
      try {
        const url = (changeInfo && changeInfo.url) || (tab && tab.url) || '';
        const m = /[#&?]xh_conv=([0-9a-zA-Z_-]{4,80})/.exec(url);
        if (m) chrome.storage.local.set({ xh_pending_conv: m[1], xh_pending_conv_at: Date.now() });
      } catch (e) { /* ignore */ }
    });
  }
} catch (e) { /* ignore */ }

// dev35：网页版自带 API 代理 —— 网页直接 fetch 第三方接口会被 CORS 拦，
// 由 content script（bridge_own_api.js）把页面的 'xh-own-api-chat' 请求转到这里，
// 用扩展的 host_permissions 去请求用户自己的 OpenAI 兼容接口，并把 SSE delta 通过 port 实时回传。
chrome.runtime.onConnect.addListener((port) => {
  if (!port || port.name !== 'xh-own-api-chat') return;
  let aborter = null;
  const safePost = (m) => { try { port.postMessage(m); } catch (e) { /* page closed */ } };
  port.onDisconnect.addListener(() => { try { if (aborter) aborter.abort(); } catch (e) { /* ignore */ } });
  port.onMessage.addListener(async (msg) => {
    if (!msg || msg.type !== 'chat') return;
    const req = msg.req || {};
    const url = String(req.url || '');
    if (!/^https?:\/\//i.test(url)) { safePost({ type: 'error', status: 0, message: '接口地址无效' }); return; }
    const headers = (req.headers && typeof req.headers === 'object') ? req.headers : {};
    const payload = (req.payload && typeof req.payload === 'object') ? req.payload : {};
    try {
      aborter = new AbortController();
      const res = await fetch(url, { method: 'POST', headers: headers, body: JSON.stringify(payload), signal: aborter.signal });
      if (!res.ok) {
        let t = '';
        try { t = await res.text(); } catch (e) { t = ''; }
        safePost({ type: 'error', status: res.status, message: String(t).replace(/\s+/g, ' ').slice(0, 260) });
        return;
      }
      const ct = String(res.headers.get('content-type') || '').toLowerCase();
      if (ct.indexOf('application/json') >= 0 || !res.body || typeof res.body.getReader !== 'function') {
        let data = null;
        try { data = await res.json(); } catch (e) { data = null; }
        safePost({ type: 'json', data: data });
        safePost({ type: 'done' });
        return;
      }
      const reader = res.body.getReader();
      const decoder = new TextDecoder('utf-8');
      let buf = '';
      try {
        while (true) {
          const step = await reader.read();
          if (step.done) break;
          buf += decoder.decode(step.value, { stream: true });
          let nl;
          while ((nl = buf.indexOf('\n')) >= 0) {
            const line = buf.slice(0, nl).replace(/\r$/, '');
            buf = buf.slice(nl + 1);
            if (line.indexOf('data:') !== 0) continue;
            const raw = line.slice(5).trim();
            if (!raw) continue;
            if (raw === '[DONE]') { safePost({ type: 'done' }); return; }
            let ev = null;
            try { ev = JSON.parse(raw); } catch (e) { continue; }
            const ch = (ev && ev.choices && ev.choices[0]) || null;
            if (!ch) continue;
            const d = ch.delta || ch.message || {};
            const out = {};
            if (d.content) out.content = String(d.content);
            if (d.reasoning_content) out.reasoning = String(d.reasoning_content);
            if (out.content || out.reasoning) safePost({ type: 'delta', delta: out });
          }
        }
        safePost({ type: 'done' });
      } finally {
        try { reader.cancel(); } catch (e) { /* ignore */ }
      }
    } catch (e) {
      if (e && e.name === 'AbortError') return;
      safePost({ type: 'error', status: 0, message: String((e && e.message) || e) });
    }
  });
});
