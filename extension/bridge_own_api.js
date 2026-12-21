/* XiaohaiGPT 网页助手 dev35 — 把扩展的「自带 API」配置送给 XiaohaiGPT 网页版（xiaohaigpt.html）。
 *
 * manifest.content_scripts 只在 xiaohaigpt 相关 URL 注入；页面拿不到 chrome.*，
 * 这里用 window.postMessage({type:'xh-own-api', config}) 传给它（config 或 null）。
 * 扩展设置里改了自带 API（chrome.storage.onChanged）会再推一次。
 */
(function () {
  'use strict';
  var KEY = 'xh_own_api';
  var lastSig = '';
  function post() {
    try {
      chrome.storage.local.get([KEY], function (got) {
        try {
          var o = got && got[KEY];
          var cfg = (o && o.enabled && o.base)
            ? { enabled: true, base: String(o.base), key: String(o.key || ''), model: String(o.model || '') }
            : null;
          var sig = JSON.stringify(cfg);
          if (sig === lastSig) return;
          lastSig = sig;
          window.postMessage({ type: 'xh-own-api', config: cfg }, '*');
        } catch (e) { /* ignore */ }
      });
    } catch (e) { /* ignore */ }
  }
  post();
  try {
    chrome.storage.onChanged.addListener(function (changes, area) {
      if (area === 'local' && changes && changes[KEY]) post();
    });
  } catch (e) { /* ignore */ }

  // dev25：网页版 BYOK 请求代理（页面 fetch 第三方 API 会被 CORS 拦）
  // 页面 postMessage {type:'xh-own-api-chat', id, req} → 这里连 background 的 port 转发，
  // background 用扩展权限 fetch，流式结果用 {type:'xh-own-api-chat-event', id, ev} 回传页面。
  window.addEventListener('message', function (ev) {
    var d = ev && ev.data;
    if (!d || typeof d !== 'object' || d.type !== 'xh-own-api-chat') return;
    var id = d.id;
    function reply(evObj) {
      try { window.postMessage({ type: 'xh-own-api-chat-event', id: id, ev: evObj }, '*'); } catch (e) { /* ignore */ }
    }
    var port;
    try { port = chrome.runtime.connect({ name: 'xh-own-api-chat' }); }
    catch (e) { reply({ type: 'error', status: 0, message: '无法连接扩展后台' }); return; }
    port.onMessage.addListener(function (m) { reply(m); });
    port.onDisconnect.addListener(function () { reply({ type: 'disconnect' }); });
    try { port.postMessage({ type: 'chat', req: d.req || {} }); }
    catch (e) { reply({ type: 'error', status: 0, message: '发送请求失败' }); }
  });
})();
