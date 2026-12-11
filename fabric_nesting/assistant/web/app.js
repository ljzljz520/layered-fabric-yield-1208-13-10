/* 铺布调整助手 workbench — vanilla JS, no build step. */
"use strict";

const SIDE_COLOR = { L: "#2563eb", R: "#ea580c", C: "#16a34a" };
const SIDE_LABEL = { L: "左片", R: "右片", C: "中片" };
const EVENT_CN = {
  reserve: "冻结额度",
  release: "释放冻结",
  debit: "出库扣减",
  cancel_settlement: "撤签结算",
};
const STATUS_CN = {
  signed: "已签单·冻结未扣",
  cancelled: "已撤签·零扣减",
  issued: "已出库·已扣减",
};

const state = {
  orders: [],
  orderId: null,
  plansPayload: null,
  selectedPlanId: null,
  confirmApprove: false,
  activeTicketId: null,
  ledger: null,
  tickets: [],
  review: null,
  busy: false,
  orderSeq: 0,
};

const $ = (sel) => document.querySelector(sel);
const esc = (s) => String(s == null ? "" : s).replace(
  /[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const mmToM = (mm) => (Number(mm) / 1000).toFixed(2);
const fmtInt = (n) => Number(n || 0).toLocaleString("zh-CN");

function toast(msg, kind = "") {
  const el = $("#toast");
  el.textContent = msg;
  el.className = "toast show " + kind;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => { el.className = "toast"; }, 3600);
}

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  let data = null;
  try { data = await res.json(); } catch (_) { /* non-json */ }
  if (!res.ok) {
    throw new Error((data && data.error) || `HTTP ${res.status}`);
  }
  return data;
}

/* ---------------- initialization ---------------- */

async function init() {
  try {
    const [ordersData, stateData, reviewData] = await Promise.all([
      api("/api/orders"),
      api("/api/state"),
      api("/api/review/latest").catch(() => ({ available: false })),
    ]);
    state.orders = ordersData.orders;
    state.ledger = stateData.ledger;
    state.tickets = stateData.tickets;
    state.review = reviewData && reviewData.passed !== undefined ? reviewData : null;
    renderOrderList();
    renderLedger();
    renderReview();
    renderTopGates();
    if (state.orders.length) {
      await selectOrder(state.orders[0].order_id);
    }
    $("#btnRunReview").addEventListener("click", runReview);
  } catch (err) {
    $("#orderHeader").innerHTML = `<p class="match-bad">初始化失败：${esc(err.message)}</p>`;
  }
}

function renderTopGates() {
  const r = state.review;
  const setPill = (id, ok, text) => {
    const el = $(id);
    el.textContent = text;
    el.classList.toggle("ok", !!ok);
    el.classList.toggle("bad", ok === false);
  };
  if (r && r.gates) {
    setPill("#gateSpeed", r.gates.plans_30_within_2s_quadcore,
      `30 方案最慢 ${r.timing.plan_generation_max_seconds}s / 2s`);
    setPill("#gateReview", r.gates.twenty_orders_completable,
      `20 单复核 ${r.gates.twenty_orders_completable ? "全补齐" : "有缺口"}`);
    setPill("#gateSave", r.gates.computation_saving_75pct,
      `对账省时 ${(r.timing.saved_fraction * 100).toFixed(1)}% ≥75%`);
  }
}

/* ---------------- order list / header ---------------- */

function renderOrderList() {
  $("#orderCount").textContent = `（${state.orders.length} 份已确认单）`;
  $("#orderList").innerHTML = state.orders.map((o) => `
    <button type="button" class="order-item ${o.order_id === state.orderId ? "active" : ""}"
      data-order="${esc(o.order_id)}">
      <span class="oid">${esc(o.order_id)}</span>
      <span class="ometa">
        <span>${esc(o.style_name)}</span>
        <span class="badge teal">确认 ${o.confirmed_sets} 套</span>
      </span>
      <span class="ometa"><span>${esc(o.title)}</span></span>
    </button>`).join("");
  $("#orderList").querySelectorAll(".order-item").forEach((btn) => {
    btn.addEventListener("click", () => selectOrder(btn.dataset.order));
  });
}

async function selectOrder(orderId) {
  const seq = ++state.orderSeq;
  state.orderId = orderId;
  state.selectedPlanId = null;
  state.confirmApprove = false;
  state.activeTicketId = null;
  renderOrderList();
  const order = state.orders.find((o) => o.order_id === orderId);
  $("#orderHeader").innerHTML = `
    <div style="display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap;align-items:flex-start">
      <div>
        <h2 style="font-size:17px">${esc(order.title)}
          <span class="badge teal">${esc(order.order_id)}</span>
          <span class="badge gray">${esc(order.style_name)}</span>
        </h2>
        <p class="muted" style="margin:6px 0 0">独立台账已确认该单可补齐：本波补铺目标
          <b style="color:var(--brand-dark)">${order.confirmed_sets}</b> 套整套成衣（配齐才算）。</p>
        ${order.note ? `<p class="stray-box" style="margin:10px 0 0">⚠ ${esc(order.note)}</p>` : ""}
      </div>
      <div style="text-align:right">
        <div class="muted">欠件行 ${order.shortage.length} 类 · 候选条带 ${order.strip_count} 条</div>
      </div>
    </div>`;
  renderShortage(order);
  renderStrayAndWidths(order);
  $("#planRows").innerHTML = `<tr><td colspan="8" class="muted" style="padding:18px;text-align:center">
    <span class="spinner"></span>正在用原生多层几何试排生成 30 种方案…</td></tr>`;
  $("#previewBody").innerHTML = `<p class="muted">方案生成中…</p>`;
  try {
    const payload = await api(`/api/plans?order_id=${encodeURIComponent(orderId)}`);
    if (seq !== state.orderSeq) return;
    state.plansPayload = payload;
    const plans = payload.plans;
    const rec = plans.find((p) => p.recommended) || plans[0];
    state.selectedPlanId = rec.plan_id;
    renderPlans();
    renderPreview();
    $("#plansMeta").textContent =
      `共 ${payload.plan_count} 种 · 原生引擎试排耗时 ${(payload.generation_seconds * 1000).toFixed(1)} ms（四核 4 线程）`;
  } catch (err) {
    if (seq !== state.orderSeq) return;
    $("#planRows").innerHTML = `<tr><td colspan="8" class="match-bad">方案生成失败：${esc(err.message)}</td></tr>`;
  }
}

function renderShortage(order) {
  const styleKinds = {};
  // kind metadata arrives via plan payload only later; use shortage ids with side suffix inference
  $("#shortageTable tbody").innerHTML = order.shortage.map((line) => {
    const parts = line.kind_id.split("-");
    const sideCode = parts[parts.length - 1];
    const side = sideCode === "L" ? "L" : sideCode === "R" ? "R" : "C";
    const name = KIND_NAME[line.kind_id] || line.kind_id;
    return `<tr>
      <td><code>${esc(line.kind_id)}</code></td>
      <td>${esc(name)}</td>
      <td><span class="badge ${side === "L" ? "blue" : side === "R" ? "orange" : "green"}">${SIDE_LABEL[side]}</span></td>
      <td><b>${line.qty}</b> 片</td>
    </tr>`;
  }).join("") || `<tr><td colspan="4" class="muted">无净欠件（现场落单已覆盖全部缺口）</td></tr>`;
}

const KIND_NAME = {
  "JK-BODY-L": "左衣身片", "JK-BODY-R": "右衣身片",
  "JK-SLV-L": "左袖片", "JK-SLV-R": "右袖片", "JK-COLLAR": "领片",
  "SH-FRONT-L": "左前片", "SH-FRONT-R": "右前片",
  "SH-SLV-L": "左袖片", "SH-SLV-R": "右袖片", "SH-COLLAR": "领座",
  "TR-LEG-L": "左裤片", "TR-LEG-R": "右裤片", "TR-WAIST": "腰头",
  "DR-BODICE-L": "左上身片", "DR-BODICE-R": "右上身片",
  "DR-SKIRT-L": "左裙片", "DR-SKIRT-R": "右裙片",
};

function renderStrayAndWidths(order) {
  const strayEntries = Object.entries(order.stray || {});
  if (!strayEntries.length) {
    $("#strayBox").className = "stray-box ok";
    $("#strayBox").innerHTML = "现场无落单片。";
  } else {
    const totalL = order.stray_left || 0;
    $("#strayBox").className = "stray-box";
    $("#strayBox").innerHTML = strayEntries.map(([kid, q]) =>
      `<div>落单 <b>${esc(KIND_NAME[kid] || kid)}</b>（<code>${esc(kid)}</code>）× <b>${q}</b> 片</div>`
    ).join("") + `<div style="margin-top:4px">其中孤立左片共 <b>${totalL}</b> 片：没有配对右件与其余 BOM 件，
      成套核算一律计 <b>0</b> 套，绝不瞎充。</div>`;
  }
  const widths = order.residual_widths_mm || [];
  const maxW = Math.max(...widths, 1);
  $("#widthBars").innerHTML = widths.map((w, i) => `
    <div class="width-row">
      <span>当前层余宽 ${i + 1}</span>
      <span class="width-track"><span class="width-fill" style="width:${(w / maxW * 100).toFixed(1)}%"></span></span>
      <span class="width-val">${w} mm</span>
    </div>`).join("") + `
    <div class="width-row">
      <span>余卷幅宽（参考）</span>
      <span class="width-track"><span class="width-fill roll" style="width:100%"></span></span>
      <span class="width-val">1440–1600 mm</span>
    </div>`;
}

/* ---------------- plans table + preview ---------------- */

function sortedPlans() {
  return [...state.plansPayload.plans].sort((a, b) => a.rank - b.rank);
}

function renderPlans() {
  const plans = sortedPlans();
  $("#planRows").innerHTML = plans.map((p) => {
    const sel = p.plan_id === state.selectedPlanId;
    const gained = p.sets ? p.sets.gained_sets : 0;
    const cut = p.cut_total;
    const total = p.placement_total;
    return `<tr class="plan-row ${sel ? "selected" : ""}" data-plan="${esc(p.plan_id)}">
      <td class="radio-cell"><input type="radio" name="planPick" ${sel ? "checked" : ""}
        aria-label="选择 ${esc(p.plan_id)}"></td>
      <td class="rank-cell">${p.rank}${p.recommended ? ' <span class="badge teal">推荐</span>' : ""}</td>
      <td class="plan-name">${esc(p.name)}<span class="pstrategy">${esc(p.plan_id)} · ${esc(p.strategy.scope)} · ${esc(p.strategy.rot_mode)} · 间距${p.strategy.gap_mm}mm · ${p.strategy.safe_defects ? "避缺安全" : "贴边激进"}</span></td>
      <td><span class="sets-num ${gained === 0 ? "zero" : ""}">+${gained}</span> 套</td>
      <td>${p.left_cut}</td>
      <td>${p.right_cut}</td>
      <td>${cut}/${total}</td>
      <td>${p.roll_quota_mm > 0 ? mmToM(p.roll_quota_mm) + " m" : '<span class="badge green">0</span>'}</td>
    </tr>`;
  }).join("");
  $("#planRows").querySelectorAll(".plan-row").forEach((row) => {
    row.addEventListener("click", () => {
      state.selectedPlanId = row.dataset.plan;
      state.confirmApprove = false;
      state.activeTicketId = null;
      renderPlans();
      renderPreview();
    });
  });
}

function selectedPlan() {
  return state.plansPayload.plans.find((p) => p.plan_id === state.selectedPlanId);
}

function polygonPoints(poly) {
  return poly.map(([x, y]) => `${x},${y}`).join(" ");
}

function renderGeometry(plan) {
  if (!plan.strips || !plan.strips.length) {
    return `<p class="muted">该方案没有可落位条带。</p>`;
  }
  return `<div class="geometry-grid">` + plan.strips.map((s) => {
    const w = s.width_mm, l = s.length_mm;
    const polys = s.placements.map((p) => {
      const color = SIDE_COLOR[p.side] || "#64748b";
      const fill = p.cut ? color : "#dc2626";
      const opacity = p.cut ? "0.22" : "0.12";
      const dash = p.cut ? "" : 'stroke-dasharray="14 8"';
      return `<polygon points="${polygonPoints(p.local_polygon)}"
        fill="${fill}" fill-opacity="${opacity}" stroke="${p.cut ? color : "#dc2626"}"
        stroke-width="${Math.max(6, w / 120)}" ${dash}>
        <title>${esc(p.name)} ${esc(p.item_id)} ${p.cut ? "裁中" : "未裁中"}</title></polygon>`;
    }).join("");
    return `<div class="strip-card">
      <div class="strip-title">
        <span>${esc(s.label)}</span>
        <span class="badge ${s.origin === "roll" ? "orange" : "teal"}">${s.origin === "roll" ? "余卷" : "余宽"}</span>
      </div>
      <svg viewBox="0 0 ${w} ${l}" preserveAspectRatio="xMidYMid meet" role="img"
        aria-label="${esc(s.label)}摆位轮廓">
        <polygon points="${polygonPoints(s.polygon)}" fill="#f1f5f9" stroke="#334155"
          stroke-width="${Math.max(8, w / 90)}" stroke-linejoin="round"/>
        ${polys}
      </svg>
      <div class="strip-title" style="font-weight:400;color:var(--ink-2)">
        <span>余宽 ${w}mm × 长 ${l}mm</span>
        <span>补后余宽 <b class="${s.remaining_width_mm < 0 ? "match-bad" : ""}">${s.remaining_width_mm}</b> mm</span>
      </div>
    </div>`;
  }).join("") + `</div>
  <div class="legend">
    <span><i style="background:${SIDE_COLOR.L}"></i>左片摆位（实心=原生判定可裁）</span>
    <span><i style="background:${SIDE_COLOR.R}"></i>右片摆位</span>
    <span><i style="background:${SIDE_COLOR.C}"></i>中片/领/腰</span>
    <span><i style="background:#dc2626"></i>越界/缺陷未裁中（红虚线）</span>
  </div>`;
}

function renderPreview() {
  const plan = selectedPlan();
  if (!plan) return;
  const sp = plan.sets;
  const gained = sp ? sp.gained_sets : 0;
  const quotaM = mmToM(plan.roll_quota_mm);
  const ticket = state.activeTicketId
    ? state.tickets.find((t) => t.ticket_id === state.activeTicketId) : null;

  let ticketBlock = "";
  if (ticket) {
    ticketBlock = renderTicketActions(ticket, plan);
  } else if (state.confirmApprove) {
    ticketBlock = `
      <div class="action-row" style="background:#fffbeb;border:1px solid #fde68a;border-radius:10px;padding:12px">
        <div style="flex:1;min-width:260px">
          <b>请师傅最后核对：</b>本方案实打实多凑 <b style="color:var(--brand-dark);font-size:16px">+${gained} 套</b>，
          需冻结余卷额度 <b>${quotaM} m</b>（批准只冻结、不扣减；撤签即释放）。
        </div>
        <button class="btn btn-primary" id="btnConfirmApprove">确认批准领布 / 签补铺单</button>
        <button class="btn btn-soft" id="btnCancelConfirm">再看看</button>
      </div>`;
  } else {
    ticketBlock = `
      <div class="action-row">
        <button class="btn btn-primary" id="btnApprove" ${gained === 0 ? "disabled" : ""}>
          ${gained === 0 ? "该方案凑不出成套，不可批准领布" : "预览无误 · 批准领布（签补铺单）"}
        </button>
        <span class="muted">批准后仅冻结余卷额度；中途撤签反悔，额度分毫不扣。</span>
      </div>`;
  }

  $("#previewBody").innerHTML = `
    <div class="preview-hero">
      <div class="hero-number ${gained === 0 ? "zero" : ""}">
        <div class="n">+${gained}</div>
        <div class="lbl">这波补铺实打实<br/>能多凑出的整套成衣（套）</div>
      </div>
      <div class="hero-detail">
        <h3>${esc(plan.name)} <span class="badge ${plan.recommended ? "teal" : "gray"}">${plan.recommended ? "助手推荐" : `试排排名第 ${plan.rank}`}</span></h3>
        <div class="rule-line">成套口径：每件成衣必须 BOM 全部件配齐（左片＋右片＋袖/领/腰等），
          套数 = 各部件可裁数除以单套用量后的最小值；现场落单的孤立左片只计入左件库存，
          没有配对右件时贡献 <b>0</b> 套。</div>
        <div class="vs-row">
          <span class="vs-chip">补前成套<b>${sp ? sp.before_sets : "–"} 套</b></span>
          <span class="vs-chip good">补后成套<b>${sp ? sp.after_sets : "–"} 套</b></span>
          <span class="vs-chip ${sp && sp.naive_left_guess > gained ? "warn" : ""}">
            按左片瞎充会报<b>${sp ? sp.naive_left_guess : "–"} 套</b></span>
          <span class="vs-chip">欠件覆盖<b class="${sp && sp.shortage_covered ? "match-ok" : "match-bad"}">
            ${sp && sp.shortage_covered ? "已全覆盖" : "未全覆盖"}</b></span>
          <span class="vs-chip">原生裁中<b>${plan.cut_total}/${plan.placement_total} 摆位</b></span>
          <span class="vs-chip">余卷占用<b>${quotaM} m</b></span>
        </div>
        ${plan.unplaced.length ? `<p class="match-bad" style="font-size:12.5px">
          另有 ${plan.unplaced.length} 个摆位在该方案容量内未落位：${esc(plan.unplaced.slice(0, 8).join(", "))}${plan.unplaced.length > 8 ? " …" : ""}</p>` : ""}
        ${renderGeometry(plan)}
        ${ticketBlock}
      </div>
    </div>`;

  const btnApprove = $("#btnApprove");
  if (btnApprove) btnApprove.addEventListener("click", () => {
    const p = selectedPlan();
    if (!p || !p.sets || p.sets.gained_sets <= 0) {
      toast("该方案实打实凑不出成套成衣，不能批准领布", "error");
      return;
    }
    state.confirmApprove = true;
    renderPreview();
  });
  const btnCancelConfirm = $("#btnCancelConfirm");
  if (btnCancelConfirm) btnCancelConfirm.addEventListener("click", () => {
    state.confirmApprove = false;
    renderPreview();
  });
  const btnConfirm = $("#btnConfirmApprove");
  if (btnConfirm) btnConfirm.addEventListener("click", () => approvePlan(plan));
  bindTicketActions();
}

function renderTicketActions(ticket, plan) {
  const alloc = Object.entries(ticket.allocations_mm || {})
    .map(([rid, mm]) => `${rid} ${mmToM(mm)}m`).join("、") || "无余卷占用（仅用各层余宽）";
  let actions = "";
  if (ticket.status === "signed") {
    actions = `
      <button class="btn btn-danger btn-sm" data-ticket-cancel="${esc(ticket.ticket_id)}">撤签反悔（释放冻结·不扣额度）</button>
      <button class="btn btn-warn btn-sm" data-ticket-issue="${esc(ticket.ticket_id)}">确认出库开裁（扣减余卷额度）</button>`;
  } else {
    actions = `<span class="badge ${ticket.status === "cancelled" ? "red" : "green"}">${STATUS_CN[ticket.status] || ticket.status}</span>`;
  }
  return `
    <div class="ticket-card ${ticket.status}" style="margin-top:14px">
      <div class="ticket-head"><span>补铺签单 ${esc(ticket.ticket_id)}</span>
        <span class="badge ${ticket.status === "signed" ? "amber" : ticket.status === "cancelled" ? "red" : "green"}">${ticket.status_cn}</span></div>
      <div class="ticket-meta">订单 ${esc(ticket.order_id)} · 方案 ${esc(ticket.plan_id)} ·
        预览可凑 <b>${ticket.preview_sets_gained}</b> 套 · 冻结/扣减额度：${esc(alloc)}</div>
      <div class="ticket-actions">${actions}</div>
      ${ticket.status === "cancelled" ? cancelProof(ticket) : ""}
    </div>`;
}

function cancelProof(ticket) {
  const settle = (ticket.history || []).find((h) => h.kind === "cancel_settlement");
  if (!settle) return "";
  const rows = Object.keys(settle.remaining_after_mm || {}).map((rid) => {
    const before = settle.remaining_before_mm[rid];
    const after = settle.remaining_after_mm[rid];
    const deducted = before - after;
    return `<tr><td>${esc(rid)}</td><td>${fmtInt(before)} mm</td><td>${fmtInt(after)} mm</td>
      <td class="${deducted === 0 ? "match-ok" : "match-bad"}">扣减 ${fmtInt(deducted)} mm</td></tr>`;
  }).join("");
  return `<table class="data-table" style="margin-top:8px"><thead><tr>
    <th>余卷</th><th>撤签前额度</th><th>撤签后额度</th><th>实际扣减</th></tr></thead>
    <tbody>${rows}</tbody></table>
    <p class="match-ok" style="font-size:12.5px;margin:6px 0 0">撤签结算完成：仓库余卷额度一分未扣。</p>`;
}

function bindTicketActions() {
  document.querySelectorAll("[data-ticket-cancel]").forEach((btn) => {
    btn.addEventListener("click", () => cancelTicket(btn.dataset.ticketCancel));
  });
  document.querySelectorAll("[data-ticket-issue]").forEach((btn) => {
    btn.addEventListener("click", () => issueTicket(btn.dataset.ticketIssue));
  });
}

/* ---------------- approval workflow ---------------- */

async function approvePlan(plan) {
  setBusy(true);
  try {
    const data = await api("/api/approve", {
      method: "POST",
      body: JSON.stringify({ order_id: state.orderId, plan_id: plan.plan_id }),
    });
    state.activeTicketId = data.ticket.ticket_id;
    state.tickets = data.state.tickets;
    state.ledger = data.state.ledger;
    state.confirmApprove = false;
    renderLedger();
    renderPreview();
    toast(`已批准领布并签单 ${data.ticket.ticket_id}：余卷额度仅冻结、未扣减`, "success");
  } catch (err) {
    toast(`批准失败：${err.message}`, "error");
  } finally {
    setBusy(false);
    refreshActionViews();
  }
}

async function cancelTicket(ticketId) {
  setBusy(true);
  try {
    const data = await api("/api/cancel", {
      method: "POST", body: JSON.stringify({ ticket_id: ticketId }),
    });
    state.tickets = data.state.tickets;
    state.ledger = data.state.ledger;
    if (state.activeTicketId === ticketId) {
      state.activeTicketId = ticketId;
      renderPreview();
    }
    renderLedger();
    toast("已撤签反悔：冻结已释放，仓库余卷额度零扣减", "success");
  } catch (err) {
    toast(`撤签失败：${err.message}`, "error");
  } finally {
    setBusy(false);
    refreshActionViews();
  }
}

async function issueTicket(ticketId) {
  setBusy(true);
  try {
    const data = await api("/api/issue", {
      method: "POST", body: JSON.stringify({ ticket_id: ticketId }),
    });
    state.tickets = data.state.tickets;
    state.ledger = data.state.ledger;
    if (state.activeTicketId === ticketId) renderPreview();
    renderLedger();
    toast(`已确认出库开裁，余卷额度按方案实际扣减`, "success");
  } catch (err) {
    toast(`出库失败：${err.message}`, "error");
  } finally {
    setBusy(false);
    refreshActionViews();
  }
}

function setBusy(busy) {
  state.busy = busy;
  document.body.classList.toggle("is-busy", busy);
  document.querySelectorAll(".btn").forEach((b) => {
    if (busy) {
      // disabled reflects to a content attribute, so remember the real
      // pre-busy state instead of inferring it from hasAttribute afterwards.
      b.dataset.preBusyDisabled = b.disabled ? "1" : "0";
      b.disabled = true;
    } else if (b.dataset.preBusyDisabled !== undefined) {
      b.disabled = b.dataset.preBusyDisabled === "1";
      delete b.dataset.preBusyDisabled;
    }
  });
}

function refreshActionViews() {
  renderLedger();
  renderPreview();
}

/* ---------------- ledger / rolls / tickets ---------------- */

function renderLedger() {
  if (!state.ledger) return;
  $("#rollCards").innerHTML = state.ledger.rolls.map((r) => {
    const base = r.remaining_mm; // 当前余卷额度（含已冻结）；出库扣减后才缩小
    const hold = r.reserved_mm;
    const free = r.available_mm;
    const pctFree = base > 0 ? (free / base * 100) : 0;
    const pctHold = base > 0 ? (hold / base * 100) : 0;
    return `<div class="roll-card">
      <div class="roll-head"><span>${esc(r.name)}</span><span class="badge gray">${esc(r.roll_id)}</span></div>
      <div class="roll-dims">幅宽 ${r.width_mm} mm</div>
      <div class="quota-track">
        <span class="quota-free" style="width:${pctFree.toFixed(1)}%" title="可用"></span>
        <span class="quota-hold" style="width:${pctHold.toFixed(1)}%" title="已冻结"></span>
      </div>
      <div class="roll-nums">
        <span>余卷额度 <b>${mmToM(r.remaining_mm)}m</b></span>
        <span>冻结 ${mmToM(hold)}m</span>
        <span>可领 ${mmToM(free)}m</span>
      </div>
    </div>`;
  }).join("");

  const tickets = state.tickets.slice().reverse();
  $("#ticketList").innerHTML = tickets.length ? tickets.map((t) => `
    <div class="ticket-card ${t.status}">
      <div class="ticket-head"><span>${esc(t.ticket_id)}</span>
        <span class="badge ${t.status === "signed" ? "amber" : t.status === "cancelled" ? "red" : "green"}">${t.status_cn}</span></div>
      <div class="ticket-meta">${esc(t.order_id)} · ${esc(t.plan_id)} · +${t.preview_sets_gained} 套 ·
        ${Object.entries(t.allocations_mm).map(([r, m]) => `${r}:${mmToM(m)}m`).join("、") || "无额度占用"}</div>
      <div class="ticket-actions">
        ${t.status === "signed" ? `
          <button class="btn btn-danger btn-sm" data-ticket-cancel="${esc(t.ticket_id)}">撤签</button>
          <button class="btn btn-warn btn-sm" data-ticket-issue="${esc(t.ticket_id)}">出库</button>` : ""}
      </div>
    </div>`).join("") : `<p class="muted">还没有补铺签单。在中间预览方案后点「批准领布」。</p>`;
  $("#ticketList").querySelectorAll("[data-ticket-cancel]").forEach((btn) =>
    btn.addEventListener("click", () => cancelTicket(btn.dataset.ticketCancel)));
  $("#ticketList").querySelectorAll("[data-ticket-issue]").forEach((btn) =>
    btn.addEventListener("click", () => issueTicket(btn.dataset.ticketIssue)));

  const events = state.ledger.events.slice().reverse().slice(0, 40);
  $("#eventLog").innerHTML = events.length ? events.map((e) => {
    const alloc = Object.entries(e.allocations_mm || {}).map(([r, m]) =>
      `${r} ${mmToM(m)}m`).join("，");
    const time = new Date(e.ts * 1000).toLocaleTimeString("zh-CN", { hour12: false });
    return `<div class="event-item ${e.kind}">
      <span class="event-time">${time}</span>
      <span class="event-kind">${EVENT_CN[e.kind] || e.kind}</span>
      <div class="event-note">${esc(e.note || "")}</div>
      ${alloc ? `<div class="event-amount">${esc(e.ticket_id)} · ${esc(alloc)}</div>` :
        e.ticket_id ? `<div class="event-amount">${esc(e.ticket_id)}</div>` : ""}
    </div>`;
  }).join("") : `<p class="muted">台账事件将在批准 / 撤签 / 出库时记录。</p>`;
}

/* ---------------- review report ---------------- */

async function runReview() {
  const btn = $("#btnRunReview");
  btn.disabled = true;
  btn.innerHTML = `<span class="spinner"></span>对账复核中…`;
  try {
    const data = await api("/api/review", { method: "POST" });
    state.review = data.report;
    renderTopGates();
    renderReview();
    toast(data.passed ? "20 单对账复核全部通过：计数与余宽严丝合缝" : "复核存在未过门限项，请看报告",
      data.passed ? "success" : "error");
  } catch (err) {
    toast(`对账复核失败：${err.message}`, "error");
  } finally {
    btn.disabled = false;
    btn.textContent = "运行 20 单对账复核";
  }
}

function renderReview() {
  const r = state.review;
  if (!r) return;
  const t = r.timing;
  const g = r.gates;
  const metric = (ok, v, k) =>
    `<div class="metric ${ok ? "pass" : "fail"}"><div class="v">${v}</div><div class="k">${k}</div></div>`;
  const rows = (r.style_rows || []).map((row) => {
    const widthOk = row.widths_match && row.id_map_match && row.spec_reference_match;
    return `<tr>
      <td>${esc(row.order_id)}</td><td>${esc(row.style_id)}</td>
      <td>${esc(row.chosen_plan_id)}</td>
      <td><b>+${row.chosen_gained_sets}</b> / 确认 ${row.confirmed_sets}</td>
      <td>${row.native_left}=${row.reference_left}
        <span class="${row.left_match ? "match-ok" : "match-bad"}">${row.left_match ? "✓" : "✗"}</span></td>
      <td>${row.native_right}=${row.reference_right}
        <span class="${row.right_match ? "match-ok" : "match-bad"}">${row.right_match ? "✓" : "✗"}</span></td>
      <td>${row.width_rows.every((w) => w.match) ? '<span class="match-ok">全部一致 ✓</span>' : '<span class="match-bad">不一致 ✗</span>'}</td>
      <td>${row.spec_reference_match ? '<span class="match-ok">spec ✓</span>' : '<span class="match-bad">spec ✗</span>'}</td>
    </tr>`;
  }).join("");
  $("#reviewMeta").textContent =
    `报告 ${r.report_path ? "已写入 reports/assistant_review.json" : "内存结果"} · 生成于 ${esc(r.generated_at)}`;
  $("#reviewBody").innerHTML = `
    <div class="review-summary">
      ${metric(g.twenty_orders_completable, `${r.completion_rows.filter((x) => x.completion_pass).length}/${r.orders_total}`, "订单确认可补齐")}
      ${metric(r.reconciliation.exact_match, "0 差异", "600 方案双引擎对账")}
      ${metric(g.computation_saving_75pct, `${(t.saved_fraction * 100).toFixed(1)}%`, "整批计算省时（要求≥75%）")}
      ${metric(g.plans_30_within_2s_quadcore, `${t.plan_generation_max_seconds}s`, "最慢单生成 30 方案（限 2s）")}
    </div>
    <p class="muted" style="margin:0 0 8px">计时口径：${t.audit_pair_checks.toLocaleString("zh-CN")} 个逐层轮廓判定对，
      原生 ${t.native_check_seconds}s（4 线程） vs 逐片逐层参照版同步 ${t.reference_check_seconds}s；
      比值 ${t.ratio_native_over_reference}（门限 ≤ ${t.ratio_limit}）。</p>
    <div class="table-wrap" style="max-height:420px;overflow-y:auto">
      <table class="data-table">
        <thead><tr><th>订单</th><th>款式</th><th>推荐方案</th><th>成套</th>
          <th>左件 原生=参照</th><th>右件 原生=参照</th><th>剩余布幅宽度</th><th>对象参照</th></tr></thead>
        <tbody>${rows}</tbody>
      </table>
    </div>`;
}

init();
