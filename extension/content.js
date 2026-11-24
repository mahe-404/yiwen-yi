/* 医文译 · 页面侧：收集块 → 匹配术语 → 请求翻译 → 注入译文
 *
 * 三个性能/健壮性要点（旧版踩过的坑）：
 *   1. 术语匹配要分批让出主线程——1000 块的页面一次性同步跑会让页面卡死 2 秒以上。
 *   2. 译文注入必须同步执行——用 requestAnimationFrame 会在主线程繁忙时无限推迟，
 *      表现为"进度在走、译文一段都没出现"。这条是实测踩出来的。
 *   3. 自动翻译必须有白名单才开火；旧版在白名单为空时会在所有站点自动翻译。
 */
(() => {
  'use strict';

  const SELECTOR =
    'p,li,h1,h2,h3,h4,h5,h6,td,th,blockquote,figcaption,dd,dt,caption,summary,article>div';
  const SKIP_TAGS = new Set([
    'SCRIPT', 'STYLE', 'NOSCRIPT', 'CODE', 'PRE', 'KBD', 'SAMP',
    'TEXTAREA', 'INPUT', 'SELECT', 'SVG', 'CANVAS', 'IFRAME', 'VIDEO',
  ]);
  const CJK = /[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]/g;
  const MIN_TEXT = 15;
  const MATCH_BATCH = 40; // 每批匹配的块数，批间让出主线程

  let matcherPromise = null;
  let activePort = null;
  let running = false;
  let jobToken = 0; // 递增令牌，用于作废旧任务的结果

  // ------------------------------------------------------------ 术语库
  async function getMatcher() {
    if (!matcherPromise) {
      matcherPromise = (async () => {
        const cfg = await chrome.storage.local.get({ glossary: 'full' });
        const file = cfg.glossary === 'lite' ? 'data/glossary-lite.json' : 'data/glossary.json';
        const res = await fetch(chrome.runtime.getURL(file));
        if (!res.ok) throw new Error(`术语库加载失败 (${res.status})`);
        const dict = await res.json();
        return new MedTerm.MedTermMatcher(dict);
      })().catch((e) => {
        matcherPromise = null; // 允许下次重试
        throw e;
      });
    }
    return matcherPromise;
  }

  // ------------------------------------------------------------ 可见性
  // 注意：offsetParent === null 并不等于"不可见"。Nature / Lancet / NEJM 这类期刊站
  // 大量使用 content-visibility:auto 做长文懒渲染，视口外的正文段落 offsetParent 就是 null，
  // 直接按 null 判死会把整篇正文全部跳过（表现为"标题拦了、正文一个都没翻"）。
  function isVisible(el) {
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' || cs.opacity === '0') return false;
    if (el.offsetParent) return true;
    if (cs.position === 'fixed' || cs.position === 'sticky') return true;
    // 向上检查：祖先里只要出现 content-visibility:auto|hidden，就当它可见
    let p = el.parentElement;
    let depth = 0;
    while (p && p !== document.body && depth++ < 40) {
      const pcs = getComputedStyle(p);
      if (pcs.display === 'none') return false;
      if (pcs.contentVisibility === 'auto' || pcs.contentVisibility === 'hidden') return true;
      p = p.parentElement;
    }
    return false;
  }

  function inSkipped(el) {
    let p = el;
    while (p && p !== document.body) {
      if (SKIP_TAGS.has(p.tagName)) return true;
      if (p.classList && p.classList.contains('mtr-block')) return true;
      p = p.parentElement;
    }
    return false;
  }

  // ------------------------------------------------------------ 收集块
  let collectStats = { all: 0, invisible: 0, cjk: 0, short: 0, skippedTag: 0, nested: 0 };

  function collectBlocks(root = document.body) {
    if (!root) return [];
    collectStats = { all: 0, invisible: 0, cjk: 0, short: 0, skippedTag: 0, nested: 0 };
    const all = root.querySelectorAll(SELECTOR);
    collectStats.all = all.length;
    const candidates = [];

    for (const el of all) {
      if (el.dataset.mtrDone === '1') continue;
      if (el.firstElementChild && el.querySelector('.mtr-block')) continue;
      const text = (el.innerText || '').trim();
      if (text.length < MIN_TEXT) { collectStats.short++; continue; }
      if (!/[A-Za-z]{3}/.test(text)) { collectStats.short++; continue; }
      if (inSkipped(el)) { collectStats.skippedTag++; continue; }
      const cjk = (text.match(CJK) || []).length;
      if (cjk) {
        const alnum = (text.match(/[A-Za-z0-9]/g) || []).length || 1;
        if (cjk / alnum > 0.22) { collectStats.cjk++; continue; }
      }
      // 可见性判断较贵，放到最后
      if (!isVisible(el)) { collectStats.invisible++; continue; }
      candidates.push(el);
    }

    if (candidates.length < 2) return candidates;

    // 去掉"包含其他候选"的外层，保留最内层。
    // 旧版把方向写反了（剔除被包含的内层、保留外层），配合 SELECTOR 里的 `article>div`，
    // Nature 这类期刊站整个正文容器被选中，里面的每个 <p> 全被当成"内层"丢掉，
    // 结果就是页头面包屑翻了、正文一个字都没翻。
    const set = new Set(candidates);
    const hasCandidateChild = new Set();
    for (const el of candidates) {
      let p = el.parentElement;
      let depth = 0;
      while (p && p !== document.body && depth++ < 60) {
        if (set.has(p)) { hasCandidateChild.add(p); break; }
        p = p.parentElement;
      }
    }
    const kept = candidates.filter((el) => !hasCandidateChild.has(el));
    return kept.length ? kept : candidates;
  }

  // ------------------------------------------------------------ 进度浮层
  let hud = null;
  function ensureHud() {
    if (hud && document.documentElement.contains(hud)) return hud;
    hud = document.createElement('div');
    hud.id = 'mtr-hud';
    hud.innerHTML = '<div class="mtr-ring"><i></i></div><span class="mtr-hud-text"></span>';
    document.documentElement.appendChild(hud);
    return hud;
  }
  function showHud(text, pct) {
    const h = ensureHud();
    h.style.display = 'flex';
    h.querySelector('.mtr-hud-text').textContent = text;
    h.querySelector('.mtr-ring').style.setProperty(
      '--pct', Math.max(2, Math.min(100, pct || 0)) + '%'
    );
  }
  let hideTimer = 0;
  function hideHud(delay = 0) {
    clearTimeout(hideTimer);
    if (!hud) return;
    if (!delay) { hud.style.display = 'none'; return; }
    hideTimer = setTimeout(() => { if (hud) hud.style.display = 'none'; }, delay);
  }
  function toast(msg, ms = 2600) {
    showHud(msg, 100);
    hideHud(ms);
  }
  function clearHud() {
    clearTimeout(hideTimer);
    if (hud && hud.parentNode) hud.parentNode.removeChild(hud);
    hud = null;
  }

  // ------------------------------------------------------------ 注入
  // 直接同步插入，不再走 requestAnimationFrame：
  // rAF 在页面主线程繁忙或标签页被判定不可见时会被无限推迟，结果就是"进度在走、
  // 译文一段都没有"。48 次 appendChild 的重排代价远小于这个风险。
  let pendingInjects = [];
  const stats = { queued: 0, injected: 0, skipped: 0, lastError: '' };
  let lastHudProgress = '';
  let hudPct = 0;

  function renderHud() {
    const base = lastHudProgress || '准备中…';
    let msg = `${base} · 注入 ${stats.injected}`;
    if (stats.skipped) msg += ` 跳过 ${stats.skipped}`;
    if (stats.lastError) msg += ` · ${stats.lastError.slice(0, 36)}`;
    showHud(msg, hudPct);
  }

  function queueInject(el, translation, terms, err) {
    stats.queued++;
    try {
      if (!el || !el.isConnected || el.nodeType !== 1) { stats.skipped++; return; }
      injectNow(el, translation, terms, err);
      stats.injected++;
    } catch (e) {
      stats.skipped++;
      stats.lastError = e && e.message ? e.message : String(e);
    }
    renderHud();
  }

  function injectNow(el, translation, terms, err) {
    // 用 childNodes 判断有无自己插入过，避免 :scope 在个别元素上的兼容问题
    for (const c of el.children) {
      if (c.classList && c.classList.contains('mtr-block')) return;
    }
    const span = document.createElement('span');
    span.className = 'mtr-block';
    if (err) {
      span.classList.add('mtr-error');
      span.textContent = '翻译失败：' + err;
      // 失败不标记 done，下次点翻译会重试这一段
    } else {
      span.textContent = translation || '';
      if (terms && terms.length) {
        span.title = terms.map(([a, b]) => `${a} → ${b}`).join('\n');
      }
      el.dataset.mtrDone = '1';
    }
    el.appendChild(span);
  }

  function clearAll() {
    jobToken++; // 作废在途任务
    if (activePort) {
      try { activePort.disconnect(); } catch (_) {}
      activePort = null;
    }
    running = false;
    pendingInjects = [];
    document.querySelectorAll('.mtr-block').forEach((n) => n.remove());
    document.querySelectorAll('[data-mtr-done]').forEach((n) => delete n.dataset.mtrDone);
    document.body.classList.remove('mtr-hide');
    toast('已还原');
  }

  // ------------------------------------------------------------ 分批匹配
  async function matchAll(items, matcher) {
    let i = 0;
    while (i < items.length) {
      const end = Math.min(i + MATCH_BATCH, items.length);
      for (; i < end; i++) {
        items[i].terms = matcher.match(items[i].text);
      }
      if (i < items.length) {
        showHud(`匹配术语 ${i} / ${items.length}`, (i / items.length) * 20);
        await new Promise((r) => setTimeout(r, 0)); // 让出主线程
      }
    }
    return items.reduce((s, it) => s + it.terms.length, 0);
  }

  // ------------------------------------------------------------ 主流程
  async function translateBlocks(blocks) {
    if (!blocks.length) {
      toast('这个页面上没找到可翻译的英文段落');
      return;
    }
    if (running) { toast('正在翻译中…'); return; }

    const token = ++jobToken;
    running = true;
    stats.queued = stats.injected = stats.skipped = 0;
    stats.lastError = '';

    let matcher;
    try {
      showHud('加载术语库…', 0);
      matcher = await getMatcher();
    } catch (e) {
      running = false;
      showHud('✕ ' + (e.message || '术语库加载失败'), 100);
      hideHud(4000);
      return;
    }
    if (token !== jobToken) return; // 期间被 clearAll 打断

    const items = blocks.map((el, i) => ({
      id: i,
      text: (el.innerText || '').trim(),
      terms: [],
      el,
    }));

    const hitTotal = await matchAll(items, matcher);
    if (token !== jobToken) return;

    const cs = collectStats;
    const diag = `候选${cs.all} 不可见${cs.invisible} 中文${cs.cjk} 短${cs.short} 标${cs.skippedTag}`;
    lastHudProgress = `0/${items.length} 术语${hitTotal} | ${diag}`;
    hudPct = 20;
    renderHud();
    document.body.dataset.mtrDiag = diag;

    const port = chrome.runtime.connect({ name: 'mtr' });
    activePort = port;
    let done = 0;

    port.onMessage.addListener((msg) => {
      if (token !== jobToken) return;
      if (msg.type === 'result') {
        const it = items[msg.id];
        if (it) queueInject(it.el, msg.text, it.terms, msg.error);
      } else if (msg.type === 'progress') {
        done = msg.done;
        lastHudProgress = `${done} / ${items.length} · 术语命中 ${hitTotal}`;
        hudPct = 20 + (done / items.length) * 80;
        renderHud();
      } else if (msg.type === 'done') {
        running = false;
        if (activePort === port) activePort = null;
        lastHudProgress = `完成 ${msg.total} 段${msg.failed ? ` · 失败 ${msg.failed}` : ''}`;
        hudPct = 100;
        renderHud();
        hideHud(6000);
        try { port.disconnect(); } catch (_) {}
      } else if (msg.type === 'fatal') {
        running = false;
        if (activePort === port) activePort = null;
        showHud('✕ ' + msg.error, 100);
        hideHud(4500);
        try { port.disconnect(); } catch (_) {}
      }
    });

    port.onDisconnect.addListener(() => {
      if (activePort === port) activePort = null;
      if (running) running = false;
    });

    port.postMessage({
      type: 'job',
      items: items.map(({ id, text, terms }) => ({ id, text, terms })),
    });
  }

  async function translatePage() {
    await translateBlocks(collectBlocks());
  }

  async function translateSelection() {
    const sel = window.getSelection();
    if (!sel || sel.isCollapsed) {
      toast('先选中一段文字');
      return;
    }
    let node = sel.anchorNode;
    while (node && node.nodeType !== 1) node = node.parentElement;
    const block = node && node.closest(SELECTOR);
    if (!block) {
      toast('选中的内容不在可翻译段落里');
      return;
    }
    // 选中已翻过的段落：先清掉它的译文再重翻
    if (block.dataset.mtrDone === '1') {
      block.querySelectorAll(':scope > .mtr-block').forEach((n) => n.remove());
      delete block.dataset.mtrDone;
    }
    await translateBlocks([block]);
  }

  // ------------------------------------------------------------ 消息
  chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
    if (!msg) return;
    if (msg.type === 'MTR_ACTION') {
      const action = msg.action;
      if (action === 'page') translatePage();
      else if (action === 'selection') translateSelection();
      else if (action === 'clear') clearAll();
      else if (action === 'toggle') document.body.classList.toggle('mtr-hide');
      sendResponse({ ok: true });
      return true;
    }
    if (msg.type === 'MTR_STATUS') {
      sendResponse({
        running,
        translated: document.querySelectorAll('.mtr-block').length,
      });
      return true;
    }
  });

  // ------------------------------------------------------------ 自动翻译
  chrome.storage.local
    .get({ autoTranslate: false, autoDomains: '' })
    .then((cfg) => {
      if (!cfg.autoTranslate) return;
      const list = (cfg.autoDomains || '')
        .split(/[\s,]+/)
        .map((s) => s.trim().toLowerCase().replace(/^https?:\/\//, '').replace(/\/.*$/, ''))
        .filter(Boolean);
      // 白名单为空 = 不自动翻。旧版这里会退化成"所有站点都翻"，包括银行、内网。
      if (!list.length) return;
      const host = location.hostname.toLowerCase();
      if (!list.some((d) => host === d || host.endsWith('.' + d))) return;
      setTimeout(() => translatePage(), 800);
    })
    .catch(() => {});

  // 调试入口：只在 URL 带 ?mtr-debug 时暴露，避免任意页面脚本调用 clearAll
  if (/[?&]mtr-debug\b/.test(location.search)) {
    window.__MTR = { collectBlocks, getMatcher, translateBlocks, clearAll, translatePage, clearHud };
  }
})();
