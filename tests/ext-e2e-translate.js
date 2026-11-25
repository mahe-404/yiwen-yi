// 扩展真实翻译链路：无头 Edge + 扩展 + 指向 mock 的接口 → 断言译文真的注入到页面。
//
// 与 extension/e2e-test.js 的区别：那个只验「加载 / 消息 / 术语库读取」，没配 Key
// 所以译文块是 0。这里把 apiKey 和 baseUrl 指向 tests/mock_api.py，把翻译跑完，
// 断言页面上出现 mock 返回的中文译法。
//
// 用法（先起 mock：python tests/mock_api.py 8899）：
//     node tests/ext-e2e-translate.js
const { spawn } = require('child_process');
const http = require('http');
const fs = require('fs');
const os = require('os');
const path = require('path');

const EDGE_CANDIDATES = [
  'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
  'C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe',
  'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
];
const EDGE = EDGE_CANDIDATES.find((p) => fs.existsSync(p));
const EXT = path.resolve(__dirname, '..', 'extension');
const PORT = 9231;
const WEB = 8897;
const MOCK = process.env.MTR_MOCK || 'http://127.0.0.1:8899/v1';
const PROFILE = path.join(os.tmpdir(), 'mtr-ext-tr-' + Date.now());

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const results = [];
function check(name, cond, detail = '') {
  results.push({ name, ok: !!cond, detail });
  console.log(`  ${cond ? '✓' : '✗'} ${name}${cond ? '' : '   ' + detail}`);
}

function cdp(wsUrl, calls, timeoutMs = 30000) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(wsUrl);
    const out = {};
    let pending = calls.length;
    const timer = setTimeout(() => {
      try { ws.close(); } catch (e) {}
      reject(new Error('timeout: ' + JSON.stringify(out)));
    }, timeoutMs);
    ws.onopen = () => {
      calls.forEach((c, i) => {
        setTimeout(() => ws.send(JSON.stringify({ id: i + 1, method: c.method, params: c.params || {} })), c.delay || 0);
      });
    };
    ws.onmessage = (ev) => {
      const m = JSON.parse(ev.data);
      if (m.id && calls[m.id - 1]) {
        const c = calls[m.id - 1];
        const r = m.result?.result;
        if (m.result?.exceptionDetails) out[c.key] = 'EXC:' + (m.result.exceptionDetails.exception?.description || '');
        else out[c.key] = r ? r.value : m.result;
        pending--;
        if (pending <= 0) { clearTimeout(timer); ws.close(); resolve(out); }
      }
    };
    ws.onerror = () => { clearTimeout(timer); reject(new Error('ws error')); };
  });
}

const ev = (key, expression, delay, awaitPromise = true) => ({
  key, method: 'Runtime.evaluate',
  params: { expression, returnByValue: true, awaitPromise },
  delay,
});

(async () => {
  if (!EDGE) { console.error('找不到 Edge/Chrome'); process.exit(2); }

  const server = http.createServer((req, res) => {
    const name = req.url === '/' ? 'test-page.html' : req.url.split('?')[0].slice(1);
    const f = path.join(EXT, name);
    if (!fs.existsSync(f)) { res.writeHead(404); res.end(); return; }
    res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' });
    res.end(fs.readFileSync(f));
  });
  await new Promise((r) => server.listen(WEB, '127.0.0.1', r));
  console.log('=' .repeat(56));
  console.log('  扩展真实翻译链路（无头 Edge）');
  console.log('='.repeat(56));
  console.log(`  页面 http://127.0.0.1:${WEB}/`);
  console.log(`  接口 ${MOCK}`);

  const edge = spawn(EDGE, [
    `--user-data-dir=${PROFILE}`,
    `--load-extension=${EXT}`,
    `--disable-extensions-except=${EXT}`,
    `--remote-debugging-port=${PORT}`,
    '--no-first-run', '--no-default-browser-check', '--headless=new',
    'about:blank',
  ], { stdio: 'ignore' });

  let code = 0;
  try {
    let list = [];
    for (let i = 0; i < 40; i++) {
      await sleep(400);
      try { list = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json(); } catch (e) {}
      if (list.some((t) => t.type === 'service_worker' && /background\.js/.test(t.url))) break;
    }
    // 认扩展 ID：list 里可能同时有别的扩展的 service worker，不能只看第一个匹配。
    // 逐个试着打开它的 options.html —— 能真打开（不是 chrome-error）的那个才是我们加载的。
    const workers = list.filter((t) => t.type === 'service_worker' && /background\.js/.test(t.url));
    check('扩展 service worker 起来', workers.length > 0, '没有找到 background.js 的 worker');
    if (!workers.length) throw new Error('扩展没加载');

    const ids = [...new Set(workers.map((t) => (t.url.match(/^chrome-extension:\/\/([a-p]+)/) || [])[1]).filter(Boolean))];
    console.log(`  候选扩展 ID：${ids.join(', ')}`);

    let opt = null;
    let extId = null;
    for (const id of ids) {
      const u = `chrome-extension://${id}/options.html`;
      const tab = await (await fetch(`http://127.0.0.1:${PORT}/json/new?${encodeURIComponent(u)}`, { method: 'PUT' })).json();
      await sleep(900);
      let href = '';
      try {
        const r = await cdp(tab.webSocketDebuggerUrl, [ev('href', 'location.href', 0)], 12000);
        href = String(r.href || '');
      } catch (e) { href = ''; }
      if (href.startsWith('chrome-extension://')) {
        opt = tab;
        extId = id;
        break;
      }
      try { await fetch(`http://127.0.0.1:${PORT}/json/close/${tab.id}`); } catch (e) {}
    }
    check('找到可用的扩展 ID', !!extId, `候选 ${ids.join(',')}`);
    if (!extId) throw new Error('打开不了任何扩展页');
    console.log(`  使用扩展 ID：${extId}`);

    // 扩展页刚打开时 chrome.storage 可能还没注入，轮询等它就绪再写
    const cfg = JSON.stringify({
      apiKey: 'test-key-not-real',
      baseUrl: MOCK,
      autoTranslate: true,
      autoDomains: '127.0.0.1',
      concurrency: 2,
      qps: 5,
    });
    let setOk = '';
    let probe = '';
    for (let i = 0; i < 12 && setOk !== 'ok'; i++) {
      await sleep(700);
      const r = await cdp(opt.webSocketDebuggerUrl, [
        ev('probe', `(()=>{try{return JSON.stringify({href:location.href.slice(0,60),title:document.title.slice(0,40),chrome:typeof chrome,storage:typeof (chrome&&chrome.storage),runtime:typeof (chrome&&chrome.runtime),id:typeof (chrome&&chrome.runtime&&chrome.runtime.id)})}catch(e){return 'EXC:'+e.message}})()`, 0),
        ev('set', `(()=>{ if(!(typeof chrome!=='undefined'&&chrome.storage&&chrome.storage.local)) return 'not-ready'; return chrome.storage.local.set(${cfg}).then(()=>'ok'); })()`, 60),
      ], 15000);
      probe = String(r.probe);
      setOk = String(r.set);
    }
    check('扩展页 chrome API 就绪', probe.includes('"storage":"object"'), probe);
    check('写入扩展配置', setOk === 'ok', `${setOk} probe=${probe}`);

    const r1 = await cdp(opt.webSocketDebuggerUrl, [
      ev('read', `chrome.storage.local.get(['apiKey','baseUrl','autoTranslate']).then(c=>JSON.stringify({k:!!c.apiKey,b:c.baseUrl,a:c.autoTranslate}))`, 0),
    ], 15000);
    check('配置回读正确', String(r1.read).includes('"a":true') && String(r1.read).includes('8899'), String(r1.read));

    // 打开测试页，自动翻译应自己跑起来
    const pg = await (await fetch(`http://127.0.0.1:${PORT}/json/new?${encodeURIComponent(`http://127.0.0.1:${WEB}/`)}`, { method: 'PUT' })).json();
    await sleep(1500);

    // 轮询等译文出现（最多 30s）
    let blocks = 0;
    let hud = '';
    for (let i = 0; i < 30; i++) {
      const r = await cdp(pg.webSocketDebuggerUrl, [
        ev('blocks', `document.querySelectorAll('.mtr-block').length`, 0),
        ev('hud', `(()=>{const h=document.querySelector('#mtr-hud');return h?h.textContent.trim():'(无HUD)'})()`, 50),
      ], 15000);
      blocks = Number(r.blocks) || 0;
      hud = String(r.hud);
      if (blocks > 0) break;
      await sleep(1000);
    }
    check('HUD 出现', hud !== '(无HUD)', hud);
    check('译文块已注入（blocks > 0）', blocks > 0, `blocks=${blocks} hud=${hud}`);

    const r2 = await cdp(pg.webSocketDebuggerUrl, [
      ev('sample', `(()=>{const b=document.querySelector('.mtr-block');return b?b.textContent.slice(0,120):''})()`, 0),
      ev('cjk', `(()=>{const t=document.body.innerText;return {hasCKD:t.includes('慢性肾脏病'),hasMI:t.includes('心肌梗死'),hasPem:t.includes('帕博利珠单抗')}})()`, 100),
      ev('orig', `(()=>{const p=[...document.querySelectorAll('p')].map(e=>e.textContent).join(' ');return p.includes('chronic kidney disease')})()`, 150),
    ], 15000);
    check('注入内容非空', String(r2.sample).length > 0, String(r2.sample));
    check('译文用上了库里的指定译法（慢性肾脏病/心肌梗死/帕博利珠单抗）',
      r2.cjk && (r2.cjk.hasCKD || r2.cjk.hasMI || r2.cjk.hasPem), JSON.stringify(r2.cjk));
    check('原文保留未被替换掉', r2.orig === true, String(r2.orig));
    console.log(`\n  首个译文块：${String(r2.sample).slice(0, 100)}`);
  } catch (e) {
    console.error('  ✗ 执行失败：' + e.message);
    code = 1;
  } finally {
    edge.kill();
    await sleep(600);
    server.close();
    try { fs.rmSync(PROFILE, { recursive: true, force: true }); } catch (e) {}
  }

  const failed = results.filter((r) => !r.ok);
  console.log('\n' + '='.repeat(56));
  console.log(`  共 ${results.length} 项，通过 ${results.length - failed.length}，失败 ${failed.length}`);
  if (failed.length) code = 1;
  process.exit(code);
})();
