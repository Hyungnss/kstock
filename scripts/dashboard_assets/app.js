// kstock 로컬 대시보드. 외부 라이브러리 없음. DATA 는 서버가 이 스크립트 앞에 넣는다.
(() => {
  "use strict";
  const D = DATA;
  const el = (tag, cls, text) => {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  };
  const WD = "일월화수목금토";
  const day = (s) => `${s.slice(5)}(${WD[new Date(s + "T00:00:00").getDay()]})`;
  const price = (v, idx) => v == null ? "-" : v.toLocaleString("ko-KR", {minimumFractionDigits: idx ? 2 : 0, maximumFractionDigits: idx ? 2 : 0});
  const signed = (v, idx) => v == null ? "-" : (v > 0 ? "+" : "") + price(v, idx);
  const pct = (v, d = 2) => v == null ? "-" : (v > 0 ? "+" : "") + v.toFixed(d) + "%";
  const prob = (p) => p == null ? "-" : (p * 100).toFixed(1) + "%";
  const tone = (v) => v == null ? "flat" : v > 0 ? "up" : v < 0 ? "down" : "flat";
  const won = (v, idx) => v == null ? null : price(v, idx) + (idx ? "" : "원");
  // 예상 시가: 전날 종가가 있으면 원 단위와 갭, 없으면 갭 % 만
  const fOpen = (f, idx) => f.open != null ? `${won(f.open, idx)} (${pct(f.gap * 100)})` : `갭 ${pct(f.gap * 100)}`;
  const fBand = (f, idx) => f.low != null ? `${price(f.low, idx)} ~ ${price(f.high, idx)}` : `${pct(f.glow * 100)} ~ ${pct(f.ghigh * 100)}`;

  // 상단 시세 띠
  const strip = document.getElementById("ticker");
  for (const t of D.ticker) {
    const a = el("a", "tick" + (D.target && D.target.code === t.code ? " on" : ""));
    a.href = "/target/" + encodeURIComponent(t.code);
    const top = el("div");
    top.append(el("span", "nm", t.name), el("span", "cd", t.index ? "지수" : t.code));
    a.append(top, el("div", "px num " + tone(t.change), price(t.close, t.index)));
    a.append(el("div", "ch num " + tone(t.change), t.change == null ? "-" : `${signed(t.change, t.index)} (${pct(t.pct)})`));
    const fc = el("div", "fc num");
    const n = t.next;
    if (n && n.pred && n.pred.prob != null) {
      fc.append(`${day(n.date)} ${n.src === "bt" ? "과거 재현" : "예측"} · 오를 확률 `, el("b", tone(n.pred.prob - 0.5), prob(n.pred.prob)), el("br"));
      if (n.pred.gap != null) fc.append(`예상 시가 ${fOpen(n.pred, t.index)}`, el("br"), `80% ${fBand(n.pred, t.index)}`);
    } else {
      fc.append(n ? `${day(n.date)} 예측: ${n.status || "기록 없음"}` : "시세 없음");
    }
    a.append(fc);
    strip.append(a);
  }
  if (!D.target) return;

  // 품목 화면
  const T = D.target, IDX = T.index, MAIN = T.main, OTHER = T.other;
  const C = T.candles;  // [날짜, 시가, 고가, 저가, 종가, 거래량]
  const NEXT = T.next;
  // 다음 거래일 칸의 예측: {src, f(주 예측기), a(비교 예측기), status, reason} 또는 null
  const NP = NEXT && NEXT.pred ? {src: NEXT.src, f: NEXT.pred[MAIN], a: NEXT.pred[OTHER], status: NEXT.pred.status, reason: NEXT.pred.reason} : null;
  const SLOTS = C.length + (NEXT ? 1 : 0);
  const predOf = (d) => {
    const r = T.real[d];
    if (r) return r[MAIN] ? {src: "real", f: r[MAIN], a: r[OTHER], status: r.status} : {src: "real", status: r.status, reason: r.reason};
    const b = T.bt[d];
    return b ? {src: "bt", f: b[MAIN]} : null;
  };
  const main = document.getElementById("main");
  const left = el("div"), side = el("div", "side");
  main.append(left, side);

  // 머리
  const last = C[C.length - 1], prev = C[C.length - 2];
  const head = el("div", "head");
  head.append(el("h1", null, T.name), el("span", "muted", IDX ? "지수" : T.code));
  if (last) {
    const ch = prev ? last[4] - prev[4] : null;
    head.append(el("span", "big num " + tone(ch), price(last[4], IDX)),
                el("span", "num " + tone(ch), ch == null ? "" : `${signed(ch, IDX)} (${pct((last[4] / prev[4] - 1) * 100)})`),
                el("span", "muted", `${last[0]} 종가`));
  }
  const panel = el("div", "panel");
  panel.append(head);

  // 기간 버튼과 범례
  const bar = el("div", "bar");
  const PERIODS = [["1개월", 21], ["3개월", 63], ["6개월", 126], ["1년", 250], ["전체", 0]];
  const buttons = PERIODS.map(([label, n]) => {
    const b = el("button", null, label);
    b.onclick = () => { setPeriod(n); buttons.forEach((x) => x.classList.toggle("on", x === b)); };
    bar.append(b);
    return b;
  });
  const legend = el("div", "legend");
  const item = (color, text, dashed) => {
    const s = el("span"), i = el("i");
    i.style.background = dashed ? `repeating-linear-gradient(90deg,${color} 0 4px,transparent 4px 7px)` : color;
    s.append(i, text);
    legend.append(s);
  };
  item("var(--up)", "상승");
  item("var(--down)", "하락");
  item("var(--real)", `실제 기록 예측(${MAIN}) · 80% 구간`);
  item("var(--bt)", `과거 재현(백테스트, ${MAIN})`, true);
  item("transparent", "오른쪽 끝 테두리 칸 = 다음 거래일 예상");
  bar.append(legend);
  panel.append(bar);

  const box = el("div", "chart"), canvas = el("canvas"), tip = el("div", "tip");
  box.append(canvas, tip);
  panel.append(box);
  left.append(panel);

  // 차트 상태: 보이는 칸 [s, e)
  let s = 0, e = SLOTS, hover = null, mouseY = null, drag = null;
  const setPeriod = (n) => { e = SLOTS; s = n ? Math.max(0, SLOTS - n) : 0; draw(); };
  const css = getComputedStyle(document.documentElement);
  const color = (name) => css.getPropertyValue(name).trim();
  const COL = {up: color("--up"), down: color("--down"), flat: color("--flat"), real: color("--real"), bt: color("--bt"),
               line: color("--line"), muted: color("--muted"), text: color("--text")};
  const alpha = (hex, a) => { const n = parseInt(hex.slice(1), 16); return `rgba(${n >> 16},${(n >> 8) & 255},${n & 255},${a})`; };
  const AXIS = 78, BOTTOM = 22;
  let geo = null;

  function draw() {
    const dpr = window.devicePixelRatio || 1, W = box.clientWidth, H = box.clientHeight;
    canvas.width = W * dpr; canvas.height = H * dpr;
    const g = canvas.getContext("2d");
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, W, H);
    const plotW = W - AXIS, priceH = (H - BOTTOM) * 0.78, volTop = priceH + 8, volH = H - BOTTOM - volTop;
    const cw = plotW / Math.max(e - s, 1);
    let lo = Infinity, hi = -Infinity, vmax = 0;
    for (let i = s; i < e; i++) {
      const c = C[i];
      if (c) { lo = Math.min(lo, c[3]); hi = Math.max(hi, c[2]); vmax = Math.max(vmax, c[5] || 0); }
      const p = i < C.length ? predOf(C[i][0]) : NP;
      if (p && p.f && p.f.low != null) { lo = Math.min(lo, p.f.low); hi = Math.max(hi, p.f.high); }
    }
    if (!isFinite(lo)) { g.fillStyle = COL.muted; g.fillText("시세가 없습니다.", 20, 30); geo = null; return; }
    const padv = (hi - lo) * 0.06 || 1;
    lo -= padv; hi += padv;
    const y = (v) => 6 + (hi - v) / (hi - lo) * (priceH - 12);
    const x = (i) => (i - s) * cw;
    geo = {cw, y, x, lo, hi, priceH, plotW, H};
    g.font = "11px Malgun Gothic, sans-serif";
    g.textBaseline = "middle";
    // 가격 눈금
    g.strokeStyle = COL.line; g.fillStyle = COL.muted; g.lineWidth = 1;
    for (let k = 0; k <= 5; k++) {
      const v = lo + (hi - lo) * k / 5, yy = Math.round(y(v)) + 0.5;
      g.beginPath(); g.moveTo(0, yy); g.lineTo(plotW, yy); g.stroke();
      g.fillText(price(v, IDX), plotW + 6, yy);
    }
    g.beginPath(); g.moveTo(0, volTop - 4 + 0.5); g.lineTo(plotW, volTop - 4 + 0.5); g.stroke();
    // 날짜 눈금
    const every = Math.max(1, Math.ceil((e - s) / 7));
    g.textBaseline = "top";
    for (let i = s; i < e; i += every) {
      const d = i < C.length ? C[i][0] : NEXT.date;
      g.fillText(e - s > 300 ? d.slice(0, 7) : d.slice(2), x(i) + 2, H - BOTTOM + 5);
    }
    const body = Math.max(1, cw * 0.7), off = (cw - body) / 2;
    for (let i = s; i < e; i++) {
      // 예측: 80% 구간 띠와 예상 시가 선
      const isNext = i >= C.length;
      const p = isNext ? NP : predOf(C[i][0]);
      if (p && p.f && p.f.low != null) {
        const col = COL[p.src];
        g.fillStyle = alpha(col, isNext ? 0.35 : p.src === "real" ? 0.22 : 0.14);
        g.fillRect(x(i), y(p.f.high), cw, Math.max(1, y(p.f.low) - y(p.f.high)));
        g.strokeStyle = col; g.lineWidth = isNext ? 2.5 : 1.5;
        g.setLineDash(p.src === "bt" ? [3, 2] : []);
        const yy = y(p.f.open);
        g.beginPath(); g.moveTo(x(i), yy); g.lineTo(x(i) + cw, yy); g.stroke();
        g.setLineDash([]);
        if (isNext) g.strokeRect(x(i) + 0.5, y(p.f.high), cw - 1, y(p.f.low) - y(p.f.high));  // 다음 거래일 칸 강조
      }
      if (isNext) continue;
      const [, o, h, l, c, v] = C[i];
      const col = c > o ? COL.up : c < o ? COL.down : COL.flat;
      const cx = Math.round(x(i) + cw / 2) + 0.5;
      g.strokeStyle = col; g.fillStyle = col; g.lineWidth = 1;
      g.beginPath(); g.moveTo(cx, y(h)); g.lineTo(cx, y(l)); g.stroke();
      g.fillRect(x(i) + off, Math.min(y(o), y(c)), body, Math.max(1, Math.abs(y(o) - y(c))));
      if (vmax) {
        const vh = (v || 0) / vmax * volH;
        g.fillStyle = alpha(col, 0.55);
        g.fillRect(x(i) + off, volTop + volH - vh, body, vh);
      }
    }
    // 십자선
    if (hover != null && hover >= s && hover < e) {
      const cx = Math.round(x(hover) + cw / 2) + 0.5;
      g.strokeStyle = COL.muted; g.setLineDash([4, 3]);
      g.beginPath(); g.moveTo(cx, 0); g.lineTo(cx, H - BOTTOM); g.stroke();
      if (mouseY != null && mouseY < priceH) {
        g.beginPath(); g.moveTo(0, mouseY + 0.5); g.lineTo(plotW, mouseY + 0.5); g.stroke();
        g.setLineDash([]);
        const v = hi - (mouseY - 6) / (priceH - 12) * (hi - lo);
        g.fillStyle = "#2a2f3a"; g.fillRect(plotW, mouseY - 9, AXIS, 18);
        g.fillStyle = COL.text; g.textBaseline = "middle"; g.fillText(price(v, IDX), plotW + 6, mouseY);
      }
      g.setLineDash([]);
    }
  }

  // 툴팁
  const row = (k, v, cls) => { const r = el("div", "row"); r.append(el("span", "muted", k), el("span", "num " + (cls || ""), v)); return r; };
  function showTip(px, py) {
    tip.replaceChildren();
    const isNext = hover >= C.length;
    const d = isNext ? NEXT.date : C[hover][0];
    tip.append(el("div", "t", (isNext ? "다음 거래일 " : "") + d + `(${WD[new Date(d + "T00:00:00").getDay()]})`));
    if (!isNext) {
      const [, o, h, l, c, v] = C[hover];
      const pc = hover > 0 ? C[hover - 1][4] : null;
      tip.append(row("시가", price(o, IDX)), row("고가", price(h, IDX)), row("저가", price(l, IDX)),
                 row("종가", price(c, IDX) + (pc ? ` (${pct((c / pc - 1) * 100)})` : ""), pc ? tone(c - pc) : ""),
                 row("거래량", price(v, false)));
    }
    const p = isNext ? NP : predOf(d);
    if (!p) {
      tip.append(el("div", "s muted", isNext ? "예측 기록 없음" : "예측 없음"));
    } else {
      const head = el("div", "s");
      head.append(el("span", "src " + p.src, p.src === "real" ? "실제 기록" : "과거 재현"), ` ${MAIN}`);
      tip.append(head);
      if (!p.f) tip.append(row("상태", `${p.status || "-"}`));
      else {
        if (p.f.gap != null) tip.append(row("예상 시가", fOpen(p.f, IDX)), row("80% 구간", fBand(p.f, IDX)));
        tip.append(row("오를 확률", prob(p.f.prob)));
        if (p.a) tip.append(row(`${OTHER} 확률`, prob(p.a.prob)));
        if (!isNext && p.f.err != null) tip.append(row("실제 시가와 오차", pct(p.f.err), tone(p.f.err)), row("구간", p.f.inside ? "안" : "밖"));
        if (!isNext && p.f.hit != null) tip.append(row("방향", p.f.hit ? "적중" : "빗나감"));
      }
    }
    tip.style.display = "block";
    const bw = box.clientWidth, tw = tip.offsetWidth, th = tip.offsetHeight;
    tip.style.left = Math.min(px + 16, bw - tw - 4) + (px + 16 + tw > bw ? -tw - 24 : 0) + "px";
    tip.style.top = Math.max(4, Math.min(py + 12, box.clientHeight - th - 4)) + "px";
  }

  box.addEventListener("mousemove", (ev) => {
    const r = box.getBoundingClientRect(), px = ev.clientX - r.left, py = ev.clientY - r.top;
    if (drag && geo) {
      const shift = Math.round((drag.x - px) / geo.cw);
      const span = drag.e - drag.s;
      s = Math.min(Math.max(0, drag.s + shift), SLOTS - span); e = s + span;
    }
    if (!geo || px > geo.plotW) { hover = null; tip.style.display = "none"; draw(); return; }
    hover = Math.min(e - 1, s + Math.floor(px / geo.cw)); mouseY = py;
    draw(); showTip(px, py);
  });
  box.addEventListener("mouseleave", () => { hover = null; drag = null; tip.style.display = "none"; draw(); });
  box.addEventListener("mousedown", (ev) => { drag = {x: ev.clientX - box.getBoundingClientRect().left, s, e}; });
  window.addEventListener("mouseup", () => { drag = null; });
  box.addEventListener("wheel", (ev) => {
    ev.preventDefault();
    if (!geo) return;
    const r = box.getBoundingClientRect(), frac = Math.min(1, Math.max(0, (ev.clientX - r.left) / geo.plotW));
    const span = e - s, next = Math.min(SLOTS, Math.max(10, Math.round(span * (ev.deltaY > 0 ? 1.2 : 1 / 1.2))));
    const center = s + span * frac;
    s = Math.round(center - next * frac); s = Math.min(Math.max(0, s), SLOTS - next); e = s + next;
    buttons.forEach((b) => b.classList.remove("on"));
    draw();
  }, {passive: false});
  window.addEventListener("resize", draw);

  // 오른쪽 요약 카드: 다음 거래일 예측
  const card = el("div", "panel card");
  const np = NEXT && NEXT.pred, nf = NP && NP.f;
  card.append(el("h2", null, NEXT ? `다음 거래일 ${day(NEXT.date)} 예측` : "다음 거래일 예측"));
  if (NP) card.append(el("span", "src " + NP.src, NP.src === "real" ? "실제 기록" : "과거 재현 (실제 기록 아님)"));
  if (nf && nf.prob != null) {
    const big = el("div", "fbig num " + tone(nf.prob - 0.5), `오를 확률 ${prob(nf.prob)}`);
    const gauge = el("div", "gauge"), fill = el("div");
    fill.style.width = (nf.prob * 100).toFixed(1) + "%";
    gauge.append(fill);
    card.append(big, gauge, el("div", "muted", `시가가 전날 종가보다 높을 확률 (${MAIN})`));
    if (nf.gap != null) card.append(row("예상 시가", fOpen(nf, IDX), tone(nf.gap)), row("80% 구간", fBand(nf, IDX)));
    const cmp = el("table");
    const tr = (cells, th) => { const r = el("tr"); cells.forEach((c) => r.append(el(th ? "th" : "td", "num", c))); return r; };
    cmp.append(tr(["예측기", "오를 확률", "예상 시가", "80% 구간"], true));
    for (const n of [MAIN, OTHER]) {
      const f = np[n];
      cmp.append(tr([n, f ? prob(f.prob) : "-", f && f.gap != null ? (f.open != null ? price(f.open, IDX) : pct(f.gap * 100)) : "-", f && f.gap != null ? fBand(f, IDX) : "-"]));
    }
    card.append(cmp);
  } else {
    card.append(el("div", "muted", np ? `${np.status || "기록 없음"} ${np.reason || ""}` : "아직 이 날의 예측 기록이 없습니다 (매 거래일 07:40 에 만듭니다)."));
  }
  side.append(card);

  // 누적 성적 카드
  const sc = el("div", "panel card");
  sc.append(el("h2", null, "이 품목의 누적 성적"));
  const st = el("table");
  const h = el("tr");
  ["구분", "적중률", "MAE", "구간 적중"].forEach((t) => h.append(el("th", null, t)));
  st.append(h);
  const rate = (v) => v == null ? "-" : (v * 100).toFixed(1) + "%";
  for (const [key, label] of [["real", "실제 기록"], ["bt", "과거 재현"]]) {
    for (const r of T.stats[key]) {
      const tr = el("tr"), first = el("td");
      first.append(el("span", "src " + key, label), ` ${r.name}`);
      tr.append(first, el("td", "num", `${rate(r.hit)} (${r.n_hit})`), el("td", "num", r.mae == null ? "-" : r.mae.toFixed(2) + "%"),
                el("td", "num", rate(r.cover)));
      st.append(tr);
    }
  }
  sc.append(st, el("div", "muted", `적중률 옆 괄호는 채점한 날 수(보합 뺌). 실제 기록은 ${T.min_days} 거래일 전까지 판단 보류. MAE 는 예상 시가와 실제 시가의 차이(%).`));
  side.append(sc);

  // 아래 표: 최근 예측과 실제(최신이 위)
  const tp = el("div", "panel full");
  tp.append(el("h2", null, `최근 예측과 실제 (${MAIN})`));
  const tb = el("table"), hr = el("tr");
  ["날짜", "출처", "오를 확률", "예상 시가", "실제 시가", "오차", "방향", "80% 구간"].forEach((t) => hr.append(el("th", null, t)));
  tb.append(hr);
  const openOf = Object.fromEntries(C.map((c) => [c[0], c[1]]));
  const days = [...new Set([...Object.keys(T.real), ...Object.keys(T.bt)])].sort().reverse().slice(0, 40);
  for (const d of days) {
    const p = predOf(d), tr = el("tr"), src = el("td");
    src.append(el("span", "src " + p.src, p.src === "real" ? "실제 기록" : "과거 재현"));
    const f = p.f;
    tr.append(el("td", "num", day(d)), src);
    if (!f) { tr.append(el("td", "muted", p.status || "-")); for (let k = 0; k < 5; k++) tr.append(el("td", null, "-")); }
    else {
      tr.append(el("td", "num", prob(f.prob)), el("td", "num", f.gap == null ? "-" : f.open != null ? price(f.open, IDX) : pct(f.gap * 100)),
                el("td", "num", price(openOf[d], IDX)), el("td", "num " + tone(f.err), f.err == null ? "-" : pct(f.err)),
                el("td", f.hit == null ? "muted" : f.hit ? "up" : "down", f.hit == null ? "-" : f.hit ? "적중" : "빗나감"),
                el("td", null, f.inside == null ? "-" : f.inside ? "안" : "밖"));
    }
    tb.append(tr);
  }
  tp.append(tb);
  main.append(tp);

  buttons[1].click();  // 기본 3개월
})();
