/* 术语匹配：把术语库转成哈希表，按 token 生成 1..N 词短语查表。
 *
 * 为什么不用 AC 自动机：
 *   网页文本主要是"按空格分词的英文"，短语查表的复杂度是 O(tokens × maxWords)，
 *   41k 键的普通对象查表是 O(1)，比在 content script 里构建自动机（几百毫秒）划算得多。
 *
 * 边界处理：
 *   - token 化天然保证词边界，`rat` 不会命中 `rate`
 *   - 首尾标点一律剥掉，`(pembrolizumab)` 与 `pembrolizumab,` 都能命中
 *   - 内部保留 - 和 '（TGF-beta / rat's / IL-6）
 *   - 复数/过去式回退：rats→rat, courses→course, sequenced→sequence
 */
(function (global) {
  'use strict';

  // 英文屈折回退。顺序即优先级——先试最常见的、删字符最少的规则。
  // 注意不要放 /es$/：它会把 cases 砍成 cas，而 cas 是「颈动脉支架植入术」的缩写，
  // 于是 "12% of cases" 被翻译成「12% 的颈动脉支架植入术」。宁可少命中，不可错绑。
  const PLURAL_RULES = [
    [/ies$/, 'y', 4],   // studies -> study
    [/d$/, '', 4],      // sequenced -> sequence / measured -> measure
    [/s$/, '', 3],      // cases -> case / rats -> rat
  ];

  // 回退命中时，译文长度与原文长度要相称；cas(3) -> 颈动脉支架植入术(9) 这种直接判死
  const MAX_TARGET_RATIO = 2.5;
  // 短于此长度的 token 不做屈折回退：3 字母词回退后只剩 2 字母，误命中率陡增
  const MIN_STEM_LEN = 4;

  /* 短缩写语境判定 —— 医学库里 259 条 1~3 字母术语，几乎全是专科缩写，
   * 而其中一批字母串本身就是普通英文词：let / sad / bed / pro / act / lap / nap / tea…
   * 不设防的话 "let us consider" 会变成「线性能量传递 us consider」。
   *
   * 判据：库里原始写法是大写缩写（RCT / ACT / CBC），正文里也应当大写出现。
   * 所以要求原文对应 token 至少含一个大写字母；给小写也常用的普通词留白名单。
   */
  const SHORT_ABBR = /^[a-z]{1,3}$/;
  const ABBR_EXEMPT = new Set(['rat']); // 「大鼠」正文常写小写 rat，不能因此丢掉

  function normToken(raw) {
    // 首尾标点全剥（含 ()、,、.、"、%）；内部的 - 和 ' 原样保留
    return raw
      .toLowerCase()
      .replace(/^[^a-z0-9]+/, '')
      .replace(/[^a-z0-9]+$/, '');
  }

  function tokenize(text) {
    return tokenizeRaw(text).toks;
  }

  /** 同时给出规范化 token 与原始写法（大小写是判缩写的唯一线索） */
  function tokenizeRaw(text) {
    const toks = [];
    const raws = [];
    const re = /[^\s]+/g;
    let m;
    while ((m = re.exec(text)) !== null) {
      const t = normToken(m[0]);
      if (t) {
        toks.push(t);
        raws.push(m[0]);
      }
    }
    return { toks, raws };
  }

  function rawHasUpper(raw) {
    return /[A-Z]/.test(raw);
  }

  /** 只剥首尾标点，保留原大小写——给 tooltip 显示用 */
  function stripEdge(raw) {
    return raw.replace(/^[^A-Za-z0-9]+/, '').replace(/[^A-Za-z0-9]+$/, '');
  }

  /** 单 token 的短字母串：只有大写出现才算缩写语境 */
  function abbrAllowed(phrase, raw) {
    if (!SHORT_ABBR.test(phrase)) return true;
    if (ABBR_EXEMPT.has(phrase)) return true;
    return rawHasUpper(raw);
  }

  function variants(tok) {
    const list = [tok];
    if (tok.length < MIN_STEM_LEN) return list;
    for (const [re, rep, minLen] of PLURAL_RULES) {
      if (re.test(tok)) {
        const base = tok.replace(re, rep);
        if (base.length >= minLen && base !== tok) list.push(base);
      }
    }
    return list;
  }

  class MedTermMatcher {
    constructor(dict) {
      this.dict = dict || {};
      this.maxWords = 1;
      for (const k of Object.keys(this.dict)) {
        // 不用 split(' ') 造数组，数空格更快
        let n = 1;
        for (let i = 0; i < k.length; i++) if (k.charCodeAt(i) === 32) n++;
        if (n > this.maxWords) this.maxWords = n;
        if (this.maxWords >= 14) { this.maxWords = 14; break; }
      }
    }

    get size() {
      return Object.keys(this.dict).length;
    }

    /**
     * 核心扫描。返回 [{i, j, en, zh}]，i/j 是 token 下标，长术语优先且互不重叠。
     * 用 running 累加短语，避免每个 (i,j) 组合都 slice().join() 造数组。
     */
    _scan(text) {
      const { toks, raws } = tokenizeRaw(text);
      const n = toks.length;
      if (!n) return { toks, raws, hits: [] };

      const hits = [];
      const maxWords = this.maxWords;

      for (let i = 0; i < n; i++) {
        const maxJ = Math.min(i + maxWords, n);
        let running = '';
        // 先拼到最长，再往回缩——这样只需要一次正向拼接
        for (let j = i; j < maxJ; j++) {
          running = j === i ? toks[j] : running + ' ' + toks[j];
        }
        // 从最长往最短试
        let phrase = running;
        for (let j = maxJ; j > i; j--) {
          let zh = this.dict[phrase];
          if (zh === undefined) {
            // 末词做屈折回退；回退命中要求译文与原词长度相称，防 cas 类错绑
            const last = toks[j - 1];
            if (last.length >= MIN_STEM_LEN) {
              const head = j - 1 > i ? toks.slice(i, j - 1).join(' ') + ' ' : '';
              for (const v of variants(last)) {
                if (v === last) continue;
                const zhAlt = this.dict[head + v];
                if (zhAlt !== undefined && zhAlt.length <= v.length * MAX_TARGET_RATIO + 2) {
                  zh = zhAlt;
                  break;
                }
              }
            }
          }
          // 短缩写必须是缩写语境（原文大写），否则 let/sad/bed 这类普通词会被错绑
          if (zh !== undefined && j === i + 1 && !abbrAllowed(phrase, raws[i])) {
            zh = undefined;
          }
          if (zh !== undefined) {
            // en 用原文写法（去首尾标点），tooltip 里看到的是 "Rats" 而不是 "rats"
            const enRaw = j === i + 1
              ? stripEdge(raws[i])
              : raws.slice(i, j).map(stripEdge).join(' ');
            hits.push({ i, j, en: enRaw, zh });
            break;
          }
          // 收缩：砍掉最后一个词（含前面的空格）
          const cut = phrase.lastIndexOf(' ');
          if (cut < 0) break;
          phrase = phrase.slice(0, cut);
        }
      }

      if (hits.length > 1) {
        // 去掉被更长命中覆盖的
        hits.sort((a, b) => (b.j - b.i) - (a.j - a.i) || a.i - b.i);
        const chosen = [];
        const taken = [];
        for (const h of hits) {
          if (taken.some((t) => !(h.j <= t.i || h.i >= t.j))) continue;
          chosen.push(h);
          taken.push(h);
        }
        chosen.sort((a, b) => a.i - b.i);
        return { toks, raws, hits: chosen };
      }
      return { toks, raws, hits };
    }

    /** 返回 [[英文, 中文], ...]，长术语优先，同译法只出现一次 */
    match(text) {
      if (!text || text.length < 4) return [];
      const { hits } = this._scan(text);
      if (!hits.length) return [];
      const seen = new Set();
      const out = [];
      for (const h of hits) {
        if (seen.has(h.zh)) continue;
        seen.add(h.zh);
        out.push([h.en, h.zh]);
      }
      return out;
    }

    /** 给 UI 用：带 token 位置的命中，便于在原文里高亮 */
    matchWithPos(text) {
      if (!text || text.length < 4) return [];
      return this._scan(text).hits;
    }
  }

  const api = { MedTermMatcher, tokenize, normToken };

  // 浏览器挂在 window；Node 测试环境挂在 module.exports，两条路径都可用
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  global.MedTerm = api;
})(typeof window !== 'undefined' ? window : globalThis);
