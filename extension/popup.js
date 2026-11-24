const $ = (s) => document.querySelector(s);

function setState(text, warn) {
  const el = $('#state');
  if (!text) {
    el.classList.remove('on');
    return;
  }
  el.textContent = text;
  el.classList.toggle('warn', !!warn);
  el.classList.add('on');
}

async function activeTab() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  return tab;
}

async function send(action) {
  const tab = await activeTab();
  if (!tab?.id) return false;
  try {
    await chrome.tabs.sendMessage(tab.id, { type: 'MTR_ACTION', action });
    return true;
  } catch (e) {
    setState('这个页面不支持（如浏览器内置页），换个普通网页试试', true);
    return false;
  }
}

// 初始化
(async () => {
  const cfg = await chrome.storage.local.get({ apiKey: '', glossary: 'full' });
  $('#termCount').textContent = cfg.glossary === 'lite' ? '精简库 2,260 条' : '全库 41,627 条';
  if (!cfg.apiKey) {
    $('#keyState').textContent = '未配置 Key';
    $('#keyState').style.color = '#b91c1c';
  } else {
    $('#keyState').textContent = 'Key ' + cfg.apiKey.slice(0, 5) + '…' + cfg.apiKey.slice(-4);
    $('#keyState').style.color = 'var(--accent)';
  }

  // 读页面状态
  const tab = await activeTab();
  if (tab?.id) {
    try {
      const st = await chrome.tabs.sendMessage(tab.id, { type: 'MTR_STATUS' });
      if (st?.translated) setState(`本页已有 ${st.translated} 段译文`);
      else setState('');
    } catch (e) {
      setState('刷新页面后可用（扩展刚安装时需刷新）', true);
    }
  }
})();

$('#btnPage').onclick = async () => {
  $('#btnPage').disabled = true;
  $('#btnPage').textContent = '翻译中…';
  const ok = await send('page');
  if (!ok) {
    $('#btnPage').disabled = false;
    $('#btnPage').textContent = '翻译这个页面';
    return;
  }
  setState('已开始，进度显示在页面右下角');
  setTimeout(() => window.close(), 900);
};

$('#btnToggle').onclick = () => send('toggle');
$('#btnClear').onclick = async () => {
  await send('clear');
  setState('已还原');
};
$('#openOpt').onclick = () => chrome.runtime.openOptionsPage();
