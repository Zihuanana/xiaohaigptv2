/* XiaohaiGPT 网页助手下载页 · 少量增强脚本（复制按钮 / 顶栏阴影）
   没有 JavaScript 时页面仍可完整阅读与手动复制。 */
(function () {
  'use strict';

  /* ---------- 顶栏滚动阴影 ---------- */
  var header = document.querySelector('.site-header');
  if (header) {
    var ticking = false;
    var updateHeader = function () {
      header.classList.toggle('is-scrolled', window.scrollY > 8);
      ticking = false;
    };
    window.addEventListener('scroll', function () {
      if (!ticking) {
        ticking = true;
        window.requestAnimationFrame(updateHeader);
      }
    }, { passive: true });
    updateHeader();
  }

  /* ---------- 复制按钮 ---------- */
  var toast = document.getElementById('toast');
  var toastTimer = null;

  function showToast(message) {
    if (!toast) return;
    toast.textContent = message;
    toast.classList.add('is-visible');
    window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(function () {
      toast.classList.remove('is-visible');
    }, 2000);
  }

  function legacyCopy(text) {
    var ta = document.createElement('textarea');
    ta.value = text;
    ta.setAttribute('readonly', '');
    ta.setAttribute('aria-hidden', 'true');
    ta.style.position = 'fixed';
    ta.style.top = '0';
    ta.style.left = '-9999px';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    var active = document.activeElement;
    ta.focus();
    ta.select();
    ta.setSelectionRange(0, ta.value.length);
    var ok = false;
    try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
    ta.remove();
    if (active && typeof active.focus === 'function') {
      try { active.focus({ preventScroll: true }); } catch (e) { /* ignore */ }
    }
    return ok;
  }

  function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) {
      return navigator.clipboard.writeText(text).then(function () {
        return true;
      }, function () {
        return legacyCopy(text);
      });
    }
    return Promise.resolve(legacyCopy(text));
  }

  /* 剪贴板被浏览器策略拦住时：自动选中旁边的代码，提示用户按 Ctrl/⌘+C */
  function selectCodeFor(btn) {
    var row = btn.closest('.code-row');
    var code = row && row.querySelector('code');
    if (!code || !window.getSelection || !document.createRange) return false;
    try {
      var range = document.createRange();
      range.selectNodeContents(code);
      var sel = window.getSelection();
      sel.removeAllRanges();
      sel.addRange(range);
      return true;
    } catch (e) {
      return false;
    }
  }

  var buttons = document.querySelectorAll('[data-copy]');
  Array.prototype.forEach.call(buttons, function (btn) {
    var label = btn.querySelector('.copy-label');
    var originalLabel = label ? label.textContent : '复制';
    var resetTimer = null;

    btn.addEventListener('click', function () {
      var text = btn.getAttribute('data-copy') || '';
      if (!text) return;
      copyText(text).then(function (ok) {
        var selected = false;
        if (!ok) selected = selectCodeFor(btn);
        btn.classList.toggle('is-copied', ok);
        btn.classList.toggle('is-failed', !ok);
        if (label) label.textContent = ok ? '已复制' : (selected ? '已选中' : '请手动复制');
        showToast(ok ? '已复制：' + text : (selected ? '已自动选中，请按 Ctrl / ⌘ + C 复制' : '复制失败，请手动选中文本后复制'));
        window.clearTimeout(resetTimer);
        resetTimer = window.setTimeout(function () {
          btn.classList.remove('is-copied', 'is-failed');
          if (label) label.textContent = originalLabel;
        }, 2400);
      });
    });
  });
})();
