const $ = (s) => document.querySelector(s);

const DEFAULTS = {
  apiKey: '',
  baseUrl: 'https://api.deepseek.com',
  model: 'deepseek-flash',
  concurrency: 4,
  qps: 3,
  glossary: 'full',
  autoTranslate: false,
  autoDomains: '',
};

function toast(m) {
  const t = $('#toast');
  t.textContent = m;
  t.classList.add('on');
  clearTimeout(t._t);
  t._t = setTimeout(() => t.classList.remove('on'), 1800);
}

function fill(cfg) {
  $('#apiKey').value = cfg.apiKey || '';
  $('#baseUrl').value = cfg.baseUrl || DEFAULTS.baseUrl;
  $('#model').value = cfg.model || DEFAULTS.model;
  $('#concurrency').value = cfg.concurrency ?? DEFAULTS.concurrency;
  $('#qps').value = cfg.qps ?? DEFAULTS.qps;
  $('#glossary').value = cfg.glossary || DEFAULTS.glossary;
  $('#autoTranslate').checked = !!cfg.autoTranslate;
  $('#autoDomains').value = cfg.autoDomains || '';
  $('#keyWarn').classList.toggle('on', !cfg.apiKey);
}

chrome.storage.local.get(DEFAULTS).then(fill);

$('#save').onclick = async () => {
  const cfg = {
    apiKey: $('#apiKey').value.trim(),
    baseUrl: $('#baseUrl').value.trim() || DEFAULTS.baseUrl,
    model: $('#model').value,
    concurrency: Math.max(1, Math.min(12, parseInt($('#concurrency').value, 10) || 4)),
    qps: Math.max(0.5, Math.min(20, parseFloat($('#qps').value) || 3)),
    glossary: $('#glossary').value,
    autoTranslate: $('#autoTranslate').checked,
    autoDomains: $('#autoDomains').value.trim(),
  };
  await chrome.storage.local.set(cfg);
  $('#keyWarn').classList.toggle('on', !cfg.apiKey);
  toast(cfg.apiKey ? '已保存' : '已保存（但还没填 Key）');
};

$('#reset').onclick = async () => {
  const cur = await chrome.storage.local.get(DEFAULTS);
  await chrome.storage.local.set({ ...DEFAULTS, apiKey: cur.apiKey });
  fill({ ...DEFAULTS, apiKey: cur.apiKey });
  toast('已恢复默认（Key 保留）');
};
