const root = document.documentElement;
const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)');
const themeToggle = document.querySelector('#themeToggle');
const themeColor = document.querySelector('meta[name="theme-color"]');

function applyTheme(theme, save = false) {
  root.dataset.theme = theme;
  themeToggle.setAttribute('aria-label', theme === 'dark' ? '切换到浅色模式' : '切换到深色模式');
  themeColor.setAttribute('content', theme === 'dark' ? '#171b26' : '#f5f7fb');
  if (save) {
    try { localStorage.setItem('xh-blog-theme', theme); } catch (error) { void error; }
  }
}

applyTheme(root.dataset.theme || 'light');
themeToggle.addEventListener('click', () => {
  applyTheme(root.dataset.theme === 'dark' ? 'light' : 'dark', true);
});

const menuToggle = document.querySelector('#menuToggle');
const mobileNav = document.querySelector('#mobileNav');

function setMenu(open, restoreFocus = false) {
  mobileNav.hidden = !open;
  menuToggle.setAttribute('aria-expanded', String(open));
  menuToggle.setAttribute('aria-label', open ? '关闭导航菜单' : '打开导航菜单');
  if (restoreFocus) menuToggle.focus();
}

menuToggle.addEventListener('click', () => setMenu(mobileNav.hidden));
mobileNav.querySelectorAll('a').forEach((link) => link.addEventListener('click', () => setMenu(false)));
document.addEventListener('keydown', (event) => {
  if (event.key === 'Escape' && !mobileNav.hidden) setMenu(false, true);
});
matchMedia('(min-width: 901px)').addEventListener('change', (event) => {
  if (event.matches) setMenu(false);
});
document.querySelectorAll('.toc-mobile a').forEach((link) => {
  link.addEventListener('click', () => { link.closest('details').open = false; });
});

const tabs = [...document.querySelectorAll('[role="tab"][data-tab]')];
const panels = [...document.querySelectorAll('[role="tabpanel"][data-panel]')];

function activateTab(tab, focus = false) {
  const name = tab.dataset.tab;
  tabs.forEach((item) => {
    const active = item === tab;
    item.setAttribute('aria-selected', String(active));
    item.tabIndex = active ? 0 : -1;
  });
  panels.forEach((panel) => {
    panel.hidden = panel.dataset.panel !== name;
    panel.classList.remove('panel-motion', 'panel-visible');
  });
  const activePanel = panels.find((panel) => panel.dataset.panel === name);
  if (activePanel && !reducedMotion.matches) {
    activePanel.classList.add('panel-motion');
    requestAnimationFrame(() => requestAnimationFrame(() => activePanel.classList.add('panel-visible')));
  }
  if (focus) tab.focus();
}

tabs.forEach((tab, index) => {
  tab.addEventListener('click', () => activateTab(tab));
  tab.addEventListener('keydown', (event) => {
    let next = null;
    if (event.key === 'ArrowRight') next = (index + 1) % tabs.length;
    if (event.key === 'ArrowLeft') next = (index - 1 + tabs.length) % tabs.length;
    if (event.key === 'Home') next = 0;
    if (event.key === 'End') next = tabs.length - 1;
    if (next !== null) {
      event.preventDefault();
      activateTab(tabs[next], true);
    }
  });
});

const progress = document.querySelector('#readingProgress');
const backToTop = document.querySelector('#backToTop');
const sections = [...document.querySelectorAll('.article-section[data-title]')];
const tocLinks = [...document.querySelectorAll('.toc a')];
let ticking = false;

function updateScrollUI() {
  const y = window.scrollY;
  const available = Math.max(1, document.documentElement.scrollHeight - window.innerHeight);
  progress.style.transform = `scaleX(${Math.min(1, Math.max(0, y / available))})`;
  backToTop.hidden = y < 700;

  let current = sections[0];
  for (const section of sections) {
    if (section.getBoundingClientRect().top <= 180) current = section;
    else break;
  }
  tocLinks.forEach((link) => {
    const active = link.getAttribute('href') === `#${current.id}`;
    link.classList.toggle('active', active);
    if (active) link.setAttribute('aria-current', 'location');
    else link.removeAttribute('aria-current');
  });
  ticking = false;
}

function requestScrollUI() {
  if (!ticking) {
    ticking = true;
    requestAnimationFrame(updateScrollUI);
  }
}

window.addEventListener('scroll', requestScrollUI, { passive: true });
window.addEventListener('resize', requestScrollUI);
window.addEventListener('load', requestScrollUI);
updateScrollUI();

backToTop.addEventListener('click', () => {
  window.scrollTo({ top: 0, behavior: reducedMotion.matches ? 'auto' : 'smooth' });
});

if (!reducedMotion.matches) {
  root.classList.add('motion-ok');
  const revealItems = [...document.querySelectorAll('.hero-copy > *, .hero-figure, .article-section h2, .article-section > .section-lede, .update-list article, .page-demo, .scenario-tabs, .media-split, .document-flow, .document-showcase, .answer-grid article, .roadmap, .privacy-grid, .privacy-shot, .permission-note, .faq details, .closing')];
  const groupCounts = new Map();
  revealItems.forEach((item) => {
    const count = groupCounts.get(item.parentElement) || 0;
    groupCounts.set(item.parentElement, count + 1);
    item.classList.add('reveal');
    item.style.setProperty('--reveal-delay', `${Math.min(count, 4) * 40}ms`);
  });
  const revealObserver = new IntersectionObserver((entries) => {
    entries.forEach((entry) => {
      if (entry.isIntersecting) {
        entry.target.classList.add('is-visible');
        revealObserver.unobserve(entry.target);
      }
    });
  }, { threshold: 0.08, rootMargin: '0px 0px -5% 0px' });
  revealItems.forEach((item) => revealObserver.observe(item));
  reducedMotion.addEventListener('change', (event) => {
    if (event.matches) {
      revealObserver.disconnect();
      root.classList.remove('motion-ok');
      revealItems.forEach((item) => item.classList.remove('reveal', 'is-visible'));
    }
  });
}

const heroFigure = document.querySelector('.hero-figure');
const browserFrame = heroFigure.querySelector('.browser-frame');
const finePointer = matchMedia('(hover: hover) and (pointer: fine)');
if (finePointer.matches) {
  let targetX = 0;
  let targetY = 0;
  let currentX = 0;
  let currentY = 0;
  let frameRequest = null;
  const renderTilt = () => {
    currentX += (targetX - currentX) * 0.16;
    currentY += (targetY - currentY) * 0.16;
    browserFrame.style.setProperty('--tilt-x', `${currentX.toFixed(3)}deg`);
    browserFrame.style.setProperty('--tilt-y', `${currentY.toFixed(3)}deg`);
    if (Math.abs(targetX - currentX) + Math.abs(targetY - currentY) > 0.006 && !reducedMotion.matches) {
      frameRequest = requestAnimationFrame(renderTilt);
    } else {
      frameRequest = null;
    }
  };
  const requestTilt = () => {
    if (frameRequest === null && !reducedMotion.matches) frameRequest = requestAnimationFrame(renderTilt);
  };
  heroFigure.addEventListener('pointermove', (event) => {
    if (reducedMotion.matches) return;
    const rect = heroFigure.getBoundingClientRect();
    targetY = ((event.clientX - rect.left) / rect.width - 0.5) * 4;
    targetX = -((event.clientY - rect.top) / rect.height - 0.5) * 3;
    requestTilt();
  });
  heroFigure.addEventListener('pointerleave', () => {
    targetX = 0;
    targetY = 0;
    requestTilt();
  });
  reducedMotion.addEventListener('change', (event) => {
    if (event.matches) {
      if (frameRequest !== null) cancelAnimationFrame(frameRequest);
      frameRequest = null;
      browserFrame.style.removeProperty('--tilt-x');
      browserFrame.style.removeProperty('--tilt-y');
    }
  });
}
