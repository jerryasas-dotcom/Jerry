// 沖浪：市場總覽（台股走勢 / 日K、台指期日夜盤、美股三大指數與期貨）
// 盤前情境分數（夜盤＋費半＋台積電ADR＋那斯達克期貨）會調整候選股評分；候選股可一鍵加入自選。
(function () {
  const P = (window.CHONGLANG_CONFIG || {}).QUOTE_PROXY ? window.CHONGLANG_CONFIG.QUOTE_PROXY.replace(/\/$/, '') : '';
  const UP = '#e5484d', DN = '#2f9e5a';
  const US = [['^IXIC', '那斯達克指數'], ['^GSPC', 'S&P500 指數'], ['^DJI', '道瓊指數']];
  const USR = [['^SOX', '費城半導體指數'], ['TSM', '台積電 ADR'], ['NQ=F', '小那斯達克期貨'], ['ES=F', '小 S&P 期貨'], ['YM=F', '小道瓊期貨']];
  const TECH = ['半導體業', '電子零組件業', '電腦及週邊設備業', '光電業', '通信網路業', '其他電子業', '電子通路業', '資訊服務業', '數位雲端'];
  const M = { tab: 'tw', twSel: 't00', twMode: 'line', usSym: '^IXIC', us: {}, tw: {}, kd: null, fut: [], spot: {}, bias: null, chart: null, timer: null };
  const n = v => (v === null || v === undefined || v === '' || isNaN(+v)) ? null : +v;
  const f2 = (v, d = 2) => v == null ? '—' : (+v).toLocaleString('zh-TW', { minimumFractionDigits: d, maximumFractionDigits: d });
  const chgHTML = (d, p, dd = 2) => d == null ? '<span class="flat">—</span>' :
    `<span class="${d > 0 ? 'up' : d < 0 ? 'down' : 'flat'}">${d > 0 ? '▲' : d < 0 ? '▼' : ''}${f2(Math.abs(d), dd)}（${p > 0 ? '+' : ''}${f2(p)}%）</span>`;

  // ---------- 版面
  const css = document.createElement('style');
  css.textContent = `
  #mo .motabs{display:flex;gap:4px;border-bottom:1px solid var(--grid);margin:-4px 0 10px;overflow-x:auto}
  #mo .motab{background:none;border:none;border-bottom:2px solid transparent;border-radius:0;color:var(--ink-2);padding:6px 10px;font-size:15px;white-space:nowrap}
  #mo .motab.on{color:var(--ink);border-bottom-color:var(--warn);font-weight:600}
  #mo .chartbar{display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;gap:8px}
  #mo .chartbar .ttl{font-weight:600;border-left:3px solid var(--warn);padding-left:8px}
  #mo .seg{display:flex;gap:4px}
  #mo .seg button{padding:3px 10px;font-size:12px}
  #mo .seg button.on{background:var(--ink);color:#111}
  #mo .chart{height:230px;position:relative}
  #mo .ctip{position:absolute;top:0;display:none;background:#000;border:1px solid var(--ring);border-radius:6px;padding:4px 8px;font-size:12px;white-space:nowrap;pointer-events:none;font-variant-numeric:tabular-nums}
  #mo .cards3{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin-top:10px}
  #mo .ic{background:var(--surface-2);border:1px solid var(--ring);border-radius:8px;padding:8px;text-align:center;cursor:pointer}
  #mo .ic.on{border-color:var(--warn);background:rgba(251,179,21,.08)}
  #mo .ic .nm{font-size:13px;color:var(--ink-2)}
  #mo .ic .px{font-size:19px;font-weight:600;font-variant-numeric:tabular-nums;margin:2px 0}
  #mo .ic .cg{font-size:12px;font-variant-numeric:tabular-nums}
  #mo .rows{margin-top:8px}
  #mo .rw{display:grid;grid-template-columns:1fr auto auto;gap:10px;padding:8px 2px;border-bottom:1px solid var(--grid);font-variant-numeric:tabular-nums;align-items:center}
  #mo .rw .v{font-weight:600;text-align:right}
  #mo .bias{display:flex;gap:10px;align-items:flex-start;padding:10px 12px;border-radius:8px;margin-bottom:10px;background:var(--surface-2);border:1px solid var(--ring)}
  #mo .bias .lbl{font-size:18px;font-weight:700;white-space:nowrap}
  #mo .bias .det{font-size:12px;color:var(--ink-2);line-height:1.6}
  #mo .note{font-size:11px;color:var(--ink-2);margin-top:6px}
  .star{background:none;border:none;color:var(--warn);font-size:18px;line-height:1;padding:0 4px;cursor:pointer}
  .adjb{font-size:11px;color:var(--ink-2);margin-left:4px}
  @media(max-width:760px){#mo .chart{height:200px}#mo .ic .px{font-size:17px}}`;
  document.head.appendChild(css);

  const sec = document.querySelector('main > section');
  const box = document.createElement('div');
  box.className = 'card'; box.id = 'mo'; box.style.marginBottom = '14px';
  box.innerHTML = `
    <div class="motabs"><button class="motab on" data-t="tw">台灣指數</button><button class="motab" data-t="us">美股行情</button></div>
    <div id="moBias"></div>
    <div class="chartbar"><span class="ttl" id="moTtl">加權指數</span>
      <span class="seg" id="moSeg"><button data-m="line" class="on">走勢</button><button data-m="k">日K</button></span></div>
    <div class="chart" id="moChart"></div>
    <div class="cards3" id="moCards"></div>
    <div class="rows" id="moRows"></div>
    <div class="note" id="moNote"></div>`;
  const lightEl = document.getElementById('light');  // 即時燈號放最上面，市場總覽接在後面
  if (lightEl) lightEl.after(box); else sec.insertBefore(box, sec.firstChild);
  box.querySelectorAll('.motab').forEach(b => b.onclick = () => {
    box.querySelectorAll('.motab').forEach(x => x.classList.toggle('on', x === b)); M.tab = b.dataset.t; paint(true);
  });
  box.querySelector('#moSeg').onclick = e => {
    const m = e.target.dataset.m; if (!m) return; M.twMode = m;
    box.querySelectorAll('#moSeg button').forEach(x => x.classList.toggle('on', x.dataset.m === m)); paint(true);
  };

  // ---------- 取資料（經由 Cloudflare Worker）
  async function j(q) { const r = await fetch(`${P}/?${q}&t=${Date.now()}`); if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); }
  async function load(full) {
    if (!P) { box.querySelector('#moNote').textContent = '尚未設定即時報價（docs/config.js）'; return; }
    const jobs = [
      j('yahoo=' + encodeURIComponent([...US, ...USR].map(x => x[0]).join(',')) + '&range=1d&interval=5m').then(d => M.us = d),
      j('taifex=1').then(d => M.fut = d),
      j('codes=').then(d => { for (const it of d.msgArray || []) M.spot[it.c] = it; }),
      j('yahoo=' + encodeURIComponent('^TWII') + '&range=1d&interval=1m').then(d => M.tw = d['^TWII'] || {}),
    ];
    if (full || !M.kd) jobs.push(j('yahoo=' + encodeURIComponent('^TWII') + '&range=6mo&interval=1d').then(d => M.kd = d['^TWII'] || null));
    const res = await Promise.allSettled(jobs);
    const bad = res.filter(x => x.status === 'rejected').length;
    box.querySelector('#moNote').textContent = (bad ? `部分資料暫時抓不到（${bad} 項）。` : '') +
      '美股與期貨約延遲 15 分鐘；台指期夜盤 15:00–05:00、日盤 08:45–13:45。';
    computeBias(); paint(full); applyBias();
  }

  // ---------- 盤前情境
  function pct(o) { if (!o || o.p == null || !o.pc) return null; return (o.p / o.pc - 1) * 100; }
  function txf(session) {   // session '1' 夜盤, '0' 日盤：台指期近一（Yahoo 奇摩 WTX&）
    return (M.fut || []).find(x => x.s === session && n(x.last) != null) || null;
  }
  function computeBias() {
    const night = txf('1'), nr = night && n(night.last) != null ? n(night.rate) : null;
    const parts = [['台指期夜盤', nr, 0.45], ['費城半導體', pct(M.us['^SOX']), 0.2], ['台積電ADR', pct(M.us['TSM']), 0.2], ['那斯達克期貨', pct(M.us['NQ=F']), 0.15]];
    const ok = parts.filter(p => p[1] != null);
    if (!ok.length) { M.bias = null; return; }
    const w = ok.reduce((a, p) => a + p[2], 0);
    const b = ok.reduce((a, p) => a + p[1] * p[2], 0) / w;
    M.bias = { v: b, parts, label: b >= 0.5 ? '偏多' : b <= -0.5 ? '偏空' : '中性', pts: Math.max(-3, Math.min(3, b * 1.5)) };
    window.CL_BIAS = M.bias;
  }
  function paintBias() {
    const el = box.querySelector('#moBias'), B = M.bias;
    if (!B) { el.innerHTML = ''; return; }
    const c = B.v >= 0.5 ? UP : B.v <= -0.5 ? DN : 'var(--ink-2)';
    el.innerHTML = `<div class="bias"><div><div class="det">盤前情境</div><div class="lbl" style="color:${c}">${B.label} ${B.v > 0 ? '+' : ''}${B.v.toFixed(2)}</div></div>
      <div class="det">${B.parts.map(p => `${p[0]} ${p[1] == null ? '—' : `<span class="${p[1] > 0 ? 'up' : p[1] < 0 ? 'down' : 'flat'}">${p[1] > 0 ? '+' : ''}${p[1].toFixed(2)}%</span>`}`).join('　')}<br>
      評分調整：電子股多方 ${B.pts >= 0 ? '+' : ''}${B.pts.toFixed(1)}、空方 ${-B.pts >= 0 ? '+' : ''}${(-B.pts).toFixed(1)}；非電子股減半。${B.v >= 0.5 ? '開高機率大，突破單留意跳空勿追。' : B.v <= -0.5 ? '開低機率大，多單縮手、空單優先。' : ''}</div></div>`;
  }

  // ---------- 依情境調整候選評分（並重新排序）
  function applyBias() {
    const r = (typeof state !== 'undefined') && state.report; if (!r || !r.longs) return;
    const pts = M.bias ? M.bias.pts : 0;
    for (const [arr, sign] of [[r.longs, 1], [r.shorts || [], -1]]) {
      for (const row of arr) {
        if (row['原始評分'] === undefined) row['原始評分'] = n(row['評分']);
        const w = TECH.includes(row['產業']) ? 1 : 0.5;
        const adj = +(sign * pts * w).toFixed(2);
        row['情境調整'] = adj; row['評分'] = +((row['原始評分'] || 0) + adj).toFixed(2);
      }
      arr.sort((a, b) => (n(b['評分']) || 0) - (n(a['評分']) || 0));
    }
    if (typeof render === 'function') render();
  }

  // ---------- 圖表（純 SVG，不需外部套件）
  let W = 640, H = 230; const PL = 6, PR = 62, PT = 14, PB = 22;
  const fit = el => { W = el.clientWidth || 640; H = el.clientHeight || 230; };
  const hhmm = (t, g) => { const d = new Date((t + g) * 1000); return String(d.getUTCHours()).padStart(2, '0') + ':' + String(d.getUTCMinutes()).padStart(2, '0'); };
  const ymd = (t, g) => { const d = new Date((t + g) * 1000); return (d.getUTCMonth() + 1) + '/' + d.getUTCDate(); };
  function frame(lo, hi) {
    const pad = (hi - lo) * 0.08 || Math.abs(hi) * 0.002 || 1; lo -= pad; hi += pad;
    const y = v => PT + (hi - v) / (hi - lo) * (H - PT - PB);
    const ticks = [hi - pad, (hi + lo) / 2, lo + pad];
    const grid = ticks.map(v => `<line x1="${PL}" x2="${W - PR}" y1="${y(v)}" y2="${y(v)}" stroke="#262626"/><text x="${W - PR + 4}" y="${y(v) + 4}" fill="#9c9c9c" font-size="11">${f2(v, v >= 1000 ? 0 : 2)}</text>`).join('');
    return { y, grid };
  }
  function tipLayer(el, xs, label) {
    const svg = el.querySelector('svg'), tip = el.querySelector('.ctip'), cross = svg.querySelector('.cross');
    const move = e => {
      const r = svg.getBoundingClientRect(), x = (e.clientX - r.left) / r.width * W;
      let i = 0, best = 1e9; xs.forEach((v, k) => { const dd = Math.abs(v - x); if (dd < best) { best = dd; i = k; } });
      cross.setAttribute('x1', xs[i]); cross.setAttribute('x2', xs[i]); cross.style.display = '';
      tip.innerHTML = label(i); tip.style.display = 'block';
      tip.style.left = Math.min(Math.max(xs[i] / W * r.width - 60, 0), r.width - 130) + 'px';
    };
    svg.onpointermove = move; svg.onpointerdown = move;
    svg.onpointerleave = () => { tip.style.display = 'none'; cross.style.display = 'none'; };
  }
  function drawLine(el, d, base, blabel) {
    fit(el);
    const g = d.g || 0, pts = [];
    (d.ts || []).forEach((t, i) => { const c = d.c && d.c[i]; if (c != null) pts.push([t, c]); });
    if (pts.length < 2) { el.innerHTML = '<div class="empty">目前沒有走勢資料</div>'; return; }
    const vals = pts.map(p => p[1]); if (base) vals.push(base);
    const lo = Math.min(...vals), hi = Math.max(...vals), F = frame(lo, hi);
    // 依當地交易時段鋪滿寬度
    const t0 = pts[0][0], t1 = Math.max(pts[pts.length - 1][0], t0 + 1);
    const x = t => PL + (t - t0) / (t1 - t0) * (W - PL - PR);
    const xs = pts.map(p => x(p[0])), ys = pts.map(p => F.y(p[1]));
    const line = xs.map((v, i) => (i ? 'L' : 'M') + v.toFixed(1) + ' ' + ys[i].toFixed(1)).join('');
    const by = F.y(base || pts[0][1]);
    const area = line + `L${xs[xs.length - 1]} ${by}L${xs[0]} ${by}Z`;
    const pv = pts.map(p => p[1]), iHi = pv.indexOf(Math.max(...pv)), iLo = pts.map(p => p[1]).indexOf(Math.min(...pts.map(p => p[1])));
    const ticks = []; let last = -1;
    pts.forEach((p, i) => { const hr = new Date((p[0] + g) * 1000).getUTCHours(); if (hr !== last) { if (last !== -1) ticks.push(i); last = hr; } });
    el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" width="100%" height="100%" style="touch-action:none;display:block">
      <defs><clipPath id="cu"><rect x="0" y="0" width="${W}" height="${by}"/></clipPath><clipPath id="cd"><rect x="0" y="${by}" width="${W}" height="${H}"/></clipPath></defs>
      ${F.grid}
      <path d="${area}" fill="rgba(229,72,77,.22)" clip-path="url(#cu)"/><path d="${area}" fill="rgba(47,158,90,.22)" clip-path="url(#cd)"/>
      <path d="${line}" fill="none" stroke="${UP}" stroke-width="2" clip-path="url(#cu)" vector-effect="non-scaling-stroke"/>
      <path d="${line}" fill="none" stroke="${DN}" stroke-width="2" clip-path="url(#cd)" vector-effect="non-scaling-stroke"/>
      <line x1="${PL}" x2="${W - PR}" y1="${by}" y2="${by}" stroke="#888" stroke-dasharray="4 4"/>
      <text x="${W - PR + 4}" y="${by - 3}" fill="#bbb" font-size="11">${base ? (blabel || '昨收') : ''}</text>
      <text x="${Math.min(xs[iHi] || 0, W - PR - 70)}" y="${(ys[iHi] || 0) - 4}" fill="#efefef" font-size="11">${f2(pts[iHi] ? pts[iHi][1] : null)}</text>
      <text x="${Math.min(xs[iLo], W - PR - 70)}" y="${ys[iLo] + 13}" fill="#efefef" font-size="11">${f2(pts[iLo][1])}</text>
      ${ticks.map(i => `<text x="${xs[i]}" y="${H - 6}" fill="#9c9c9c" font-size="11" text-anchor="middle">${new Date((pts[i][0] + g) * 1000).getUTCHours()}</text>`).join('')}
      <line class="cross" x1="0" x2="0" y1="${PT}" y2="${H - PB}" stroke="#bbb" style="display:none"/></svg><div class="ctip"></div>`;
    tipLayer(el, xs, i => `${hhmm(pts[i][0], g)}　<b>${f2(pts[i][1])}</b>${base ? `　<span class="${pts[i][1] >= base ? 'up' : 'down'}">${pts[i][1] >= base ? '+' : ''}${f2((pts[i][1] / base - 1) * 100)}%</span>` : ''}`);
  }
  function drawCandles(el, bars, g) {
    fit(el);
    if (bars.length < 2) { el.innerHTML = '<div class="empty">目前沒有日K資料</div>'; return; }
    bars = bars.slice(-80);
    const lo = Math.min(...bars.map(b => b.l)), hi = Math.max(...bars.map(b => b.h)), F = frame(lo, hi);
    const step = (W - PL - PR) / bars.length, bw = Math.max(1.5, step * 0.65);
    const xs = bars.map((b, i) => PL + step * (i + 0.5));
    const ma = len => bars.map((b, i) => i >= len - 1 ? bars.slice(i - len + 1, i + 1).reduce((a, x) => a + x.c, 0) / len : null);
    const poly = (arr, col) => '<path fill="none" stroke="' + col + '" stroke-width="1.2" vector-effect="non-scaling-stroke" d="' + arr.map((v, i) => v == null ? '' : ((i && arr[i - 1] != null ? 'L' : 'M') + xs[i].toFixed(1) + ' ' + F.y(v).toFixed(1))).join('') + '"/>';
    const m5 = ma(5), m20 = ma(20);
    const body = bars.map((b, i) => { const c = b.c >= b.o ? UP : DN, y1 = F.y(Math.max(b.o, b.c)), y2 = F.y(Math.min(b.o, b.c));
      return `<line x1="${xs[i]}" x2="${xs[i]}" y1="${F.y(b.h)}" y2="${F.y(b.l)}" stroke="${c}" vector-effect="non-scaling-stroke"/><rect x="${xs[i] - bw / 2}" y="${y1}" width="${bw}" height="${Math.max(1, y2 - y1)}" fill="${c}"/>`; }).join('');
    const lab = []; for (let i = 0; i < bars.length; i += Math.ceil(bars.length / 5)) lab.push(i);
    el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" width="100%" height="100%" style="touch-action:none;display:block">${F.grid}${body}${poly(m5, '#fbb315')}${poly(m20, '#5b9bd5')}
      ${lab.map(i => `<text x="${xs[i]}" y="${H - 6}" fill="#9c9c9c" font-size="11" text-anchor="middle">${ymd(bars[i].t, g)}</text>`).join('')}
      <text x="${PL + 2}" y="${PT - 2}" font-size="11"><tspan fill="#fbb315">MA5 ${f2(m5[m5.length - 1])}</tspan><tspan fill="#5b9bd5" dx="10">MA20 ${f2(m20[m20.length - 1])}</tspan></text>
      <line class="cross" x1="0" x2="0" y1="${PT}" y2="${H - PB}" stroke="#bbb" style="display:none"/></svg><div class="ctip"></div>`;
    tipLayer(el, xs, i => { const b = bars[i], pc = i ? bars[i - 1].c : b.o, p = (b.c / pc - 1) * 100;
      return `${ymd(b.t, g)}　開 ${f2(b.o)} 高 ${f2(b.h)} 低 ${f2(b.l)} 收 <b>${f2(b.c)}</b> <span class="${p >= 0 ? 'up' : 'down'}">${p >= 0 ? '+' : ''}${f2(p)}%</span>`; });
  }
  function paintChart() {
    const el = box.querySelector('#moChart');
    if (M.tab === 'tw' && M.twSel === 'txf') {
      const F = txf('1') || txf('0');
      box.querySelector('#moSeg').style.display = 'none';
      box.querySelector('#moTtl').textContent = '台指期近一 ' + (F && F.s === '1' ? '夜盤' : '日盤') + '走勢';
      drawLine(el, F ? { ts: F.ts, c: F.c, g: F.g || 28800 } : {}, F ? n(F.ref) : null, F && F.s === '1' ? '日盤收' : '昨收');
    } else if (M.tab === 'tw') {
      box.querySelector('#moSeg').style.display = '';
      box.querySelector('#moTtl').textContent = M.twMode === 'k' ? '加權指數 日K' : '加權指數 走勢';
      const t00 = M.spot['t00'] || {};
      if (M.twMode === 'k') {
        const k = M.kd || {}, bars = [];
        (k.ts || []).forEach((t, i) => { if (k.o[i] != null && k.c[i] != null) bars.push({ t, o: k.o[i], h: k.h[i], l: k.l[i], c: k.c[i] }); });
        // 今天若 Yahoo 還沒有收盤值，用證交所即時資料補上
        const z = n(t00.z), o = n(t00.o), hh = n(t00.h), ll = n(t00.l), lastTs = (k.ts || [])[(k.ts || []).length - 1];
        if (z && o && lastTs && (!bars.length || bars[bars.length - 1].t !== lastTs)) bars.push({ t: lastTs, o, h: hh, l: ll, c: z });
        drawCandles(el, bars, k.g || 28800);
      } else {
        drawLine(el, M.tw || {}, (M.tw && M.tw.pc) || n(t00.y));
      }
    } else {
      box.querySelector('#moSeg').style.display = 'none';
      const nm = (US.concat(USR).find(x => x[0] === M.usSym) || [, M.usSym])[1];
      box.querySelector('#moTtl').textContent = nm + ' 走勢（美東時間）';
      const d = M.us[M.usSym] || {};
      drawLine(el, d, d.pc);
    }
  }
  function card(id, nm, px, d, p, on) {
    return `<div class="ic ${on ? 'on' : ''}" data-id="${id}"><div class="nm">${nm}</div><div class="px ${d > 0 ? 'up' : d < 0 ? 'down' : ''}">${px == null ? '—' : f2(px)}</div><div class="cg">${chgHTML(d, p)}</div></div>`;
  }
  function paintCards() {
    const C = box.querySelector('#moCards'), R = box.querySelector('#moRows');
    if (M.tab === 'tw') {
      const t = M.spot['t00'] || {}, o = M.spot['o00'] || {};
      let tz = n(t.z), ty = n(t.y), oz = n(o.z), oy = n(o.y);
      if (tz == null && M.tw && M.tw.p) { tz = M.tw.p; ty = M.tw.pc; }  // 盤前：顯示前一交易日收盤
      if (oz == null && oy) { oz = oy; oy = null; }
      const night = txf('1'), day = txf('0');
      const nightLive = night && n(night.last) != null;
      const F = nightLive ? night : day;
      C.innerHTML = card('t00', '加權指數', tz, tz != null && ty ? tz - ty : null, tz != null && ty ? (tz / ty - 1) * 100 : null, M.twSel === 't00') +
        card('o00', '櫃買指數', oz, oz != null && oy ? oz - oy : null, oz != null && oy ? (oz / oy - 1) * 100 : null) +
        card('txf', F ? (nightLive ? '台指期夜盤' : '台指期日盤') : '台指期', F ? n(F.last) : null, F ? n(F.diff) : null, F ? n(F.rate) : null, M.twSel === 'txf');
      const rows = [];
      if (nightLive) {
        rows.push(['台指期日盤收盤', n(night.ref), null, null]);
        rows.push(['台指期夜盤 ›', n(night.last), n(night.diff), n(night.rate)]);
        if (n(night.hi) != null) rows.push(['夜盤最高 / 最低', f2(night.hi, 0) + ' / ' + f2(night.lo, 0), null, null]);
      } else if (day) {
        rows.push(['台指期日盤 ›', n(day.last), n(day.diff), n(day.rate)]);
        if (n(day.hi) != null) rows.push(['日盤最高 / 最低', f2(day.hi, 0) + ' / ' + f2(day.lo, 0), null, null]);
      }
      if (F && tz) rows.push(['期貨 vs 現貨（價差）', n(F.last) - tz, null, null]);
      R.innerHTML = rows.map(r => `<div class="rw"${/›/.test(r[0]) ? ' data-id="txf" style="cursor:pointer"' : ''}><span>${r[0]}</span><span class="v ${r[2] > 0 ? 'up' : r[2] < 0 ? 'down' : ''}">${typeof r[1] === 'string' ? r[1] : f2(r[1])}</span><span>${r[2] == null ? '' : chgHTML(r[2], r[3])}</span></div>`).join('');
      box.querySelectorAll('#moCards .ic[data-id="t00"], #moCards .ic[data-id="txf"], #moRows .rw[data-id]').forEach(el => el.onclick = () => { M.twSel = el.dataset.id; paint(true); });
    } else {
      const mk = ([id, nm]) => { const d = M.us[id] || {}; const p = d.p, pc = d.pc; return card(id, nm, p, p != null && pc ? p - pc : null, p != null && pc ? (p / pc - 1) * 100 : null, id === M.usSym); };
      C.innerHTML = US.map(mk).join('');
      R.innerHTML = USR.map(([id, nm]) => { const d = M.us[id] || {}; const p = d.p, pc = d.pc, dd = p != null && pc ? p - pc : null;
        return `<div class="rw" data-id="${id}" style="cursor:pointer"><span>${nm} ›</span><span class="v ${dd > 0 ? 'up' : dd < 0 ? 'down' : ''}">${p == null ? '—' : f2(p)}</span><span>${chgHTML(dd, dd != null ? (p / pc - 1) * 100 : null)}</span></div>`; }).join('');
      box.querySelectorAll('#moCards .ic, #moRows .rw[data-id]').forEach(el => el.onclick = () => { M.usSym = el.dataset.id; paint(true); });
    }
  }
  function paint() { paintBias(); paintCards(); paintChart(); }

  // ---------- 候選股：＋自選 按鈕、情境調整標示
  function decorate() {
    const inW = c => (typeof WATCH !== 'undefined') && WATCH.includes(c);
    const make = code => `<button class="star" data-star="${code}" title="${inW(code) ? '移出自選' : '加入自選'}">${inW(code) ? '★' : '☆'}</button>`;
    document.querySelectorAll('#cards .mc .r1, #tbl tbody tr td:first-child').forEach(el => {
      if (el.querySelector('.star')) return;
      const code = (el.querySelector('.code') || {}).textContent; if (!code) return;
      const rep = (typeof state !== 'undefined' && state.report) || {}; const row = [...(rep.longs || []), ...(rep.shorts || [])].find(x => x['代號'] === code.trim());
      const adj = row && row['情境調整'] ? `<span class="adjb">情境${row['情境調整'] > 0 ? '+' : ''}${row['情境調整']}</span>` : '';
      const target = el.matches('td') ? el : el.firstElementChild;
      target.insertAdjacentHTML(el.matches('td') ? 'afterbegin' : 'beforeend', make(code.trim()) + (el.matches('td') ? '' : adj));
    });
    document.querySelectorAll('[data-star]').forEach(b => b.onclick = e => {
      e.stopPropagation(); const c = b.dataset.star;
      WATCH = WATCH.includes(c) ? WATCH.filter(x => x !== c) : [c, ...WATCH];
      saveWatch(); render(); loadQuotes(true);
    });
  }
  const _render = window.render;
  window.render = function () { _render.apply(this, arguments); try { decorate(); } catch (e) { console.error(e); } };
  const _loadReport = window.loadReport;
  window.loadReport = async function () { await _loadReport.apply(this, arguments); applyBias(); };

  // ---------- 排程：台股盤中或美股盤中 30 秒，其他時間 5 分鐘
  function liveNow() {
    const now = new Date(), tw = new Date(now.toLocaleString('en-US', { timeZone: 'Asia/Taipei' }));
    const d = tw.getDay(), m = tw.getHours() * 60 + tw.getMinutes();
    const twLive = d >= 1 && d <= 5 && m >= 8 * 60 + 40 && m <= 13 * 60 + 50;
    const nightLive = (d >= 1 && d <= 5 && m >= 15 * 60) || (d >= 2 && d <= 6 && m <= 5 * 60);
    return twLive || nightLive;
  }
  function loop() { clearTimeout(M.timer); M.timer = setTimeout(async () => { if (!document.hidden) await load(false).catch(() => {}); loop(); }, liveNow() ? 30000 : 300000); }
  let rz; window.addEventListener('resize', () => { clearTimeout(rz); rz = setTimeout(paintChart, 200); });
  document.addEventListener('visibilitychange', () => { if (!document.hidden) load(false).catch(() => {}); });
  window.addEventListener('load', () => { load(true).catch(e => { box.querySelector('#moNote').textContent = '市場資料載入失敗：' + e.message; }); loop(); });
})();
