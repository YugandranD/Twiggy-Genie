"use strict";

const $ = (id) => document.getElementById(id);

const ICONS = {
  pin: "M20 10c0 5-8 12-8 12s-8-7-8-12a8 8 0 1 1 16 0ZM15 10a3 3 0 1 1-6 0 3 3 0 0 1 6 0",
  chev: "M6 9l6 6 6-6",
  clock: "M22 12A10 10 0 1 1 2 12a10 10 0 0 1 20 0ZM12 6v6l4 2",
  person: "M16 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0ZM4 21c0-4 3.6-7 8-7s8 3 8 7",
  users: "M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8M22 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75",
  chilli: "M3 19q7-1 10-11q3-3 7 2q-2 10-17 9ZM17 7q-1-5 4-5",
  spark: "M12 3l1.9 5.8a2 2 0 0 0 1.3 1.3L21 12l-5.8 1.9a2 2 0 0 0-1.3 1.3L12 21l-1.9-5.8a2 2 0 0 0-1.3-1.3L3 12l5.8-1.9a2 2 0 0 0 1.3-1.3Z",
  chat: "M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2Z",
  compass: "M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20ZM16.24 7.76l-2.12 6.36-6.36 2.12 2.12-6.36Z",
  arrow: "M12 19V5M5 12l7-7 7 7",
  bag: "M4 7h16l1.5 13h-19ZM8 7V6a4 4 0 1 1 8 0v1",
  mic: "M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3ZM19 10v2a7 7 0 0 1-14 0v-2M12 19v3M8 22h8",
  speaker: "M11 5L6 9H2v6h4l5 4V5ZM15.54 8.46a5 5 0 0 1 0 7.07M19.07 4.93a10 10 0 0 1 0 14.14",
};

const DIET_LABELS = {
  veg: "Vegetarian",
  nonveg: "Non-veg",
  jain: "Jain",
  eggetarian: "Eggetarian",
};

const STAGES = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"];
const STAGE_LABELS = {
  PLACED: "Placed",
  ACCEPTED: "Accepted",
  PREPARING: "Preparing",
  OUT_FOR_DELIVERY: "On the way",
  DELIVERED: "Delivered",
  CANCELLED: "Cancelled",
};

const CUISINE_IMAGES = {
  biryani: "assets/biryani.jpg",
  "south indian": "assets/south_indian.jpg",
  "north indian": "assets/biryani.jpg",
  "street food": "assets/street_food.jpg",
  chinese: "bowl.svg",
  desserts: "assets/desserts.jpg",
  healthy: "assets/healthy.jpg",
  seafood: "assets/seafood.jpg",
};

function renderIcons(root = document) {
  root.querySelectorAll("i[data-icon]").forEach((el) => {
    const path = ICONS[el.dataset.icon];
    if (!path) return;
    el.innerHTML =
      '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="' +
      path +
      '"/></svg>';
  });
}

let token = sessionStorage.token;
let profile = null;
let cart = null;
let busy = false;
let ttsEnabled = false;
let recognition = null;
let listening = false;
let toastTimer = null;
const watches = new Map();
const liveTimelines = new Map();

function node(tag, parent, text = "", cls = "") {
  const e = document.createElement(tag);
  if (text !== "") e.textContent = text;
  if (cls) e.className = cls;
  if (parent) parent.append(e);
  return e;
}

function btn(parent, text, action, cls = "") {
  const b = node("button", parent, text, cls);
  b.type = "button";
  b.onclick = action;
  return b;
}

function toast(msg, ms = 2600) {
  const el = $("toast");
  el.textContent = msg;
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    el.hidden = true;
  }, ms);
}

function scrollBottom() {
  const sc = $("scroll");
  sc.scrollTop = sc.scrollHeight;
}

function speakText(text) {
  if (!("speechSynthesis" in window) || !text) return;
  try {
    window.speechSynthesis.cancel();
    const utter = new SpeechSynthesisUtterance(text);
    utter.lang = "en-IN";
    utter.rate = 1.02;
    window.speechSynthesis.speak(utter);
  } catch {
    // Ignore speech synthesis errors on restricted browsers
  }
}

async function api(path, data, method = data !== undefined ? "POST" : "GET", signal) {
  const headers = { "Content-Type": "application/json" };
  if (token) headers.Authorization = "Bearer " + token;
  const res = await fetch("/api/" + path, {
    method,
    headers,
    body: data !== undefined ? JSON.stringify(data) : undefined,
    signal,
  });
  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const parsed = await res.json();
      detail = typeof parsed.detail === "string" ? parsed.detail : parsed.detail?.[0]?.msg || detail;
    } catch {
      // Non-JSON error body
    }
    if (res.status === 401 && token && !path.startsWith("login") && !path.startsWith("signup")) {
      sessionStorage.clear();
      location.reload();
    }
    throw Error(detail);
  }
  const ct = res.headers.get("content-type") || "";
  return ct.includes("text/event-stream") ? res : res.json();
}

const tool = (name, args = {}) => api("tools/" + name, args);

function openModal(title) {
  $("error").textContent = "";
  $("title").textContent = title;
  $("content").replaceChildren();
  $("modal").showModal();
  return $("content");
}

function showError(e) {
  const msg = e?.message || String(e);
  if ($("modal").open) {
    $("error").textContent = msg;
  } else {
    toast(msg, 3600);
  }
}

function fssaiDot(vegType) {
  const span = document.createElement("span");
  span.className = "fssai " + (vegType === "nonveg" ? "nonveg" : vegType === "egg" ? "egg" : "veg");
  span.title = vegType === "nonveg" ? "Non-vegetarian" : vegType === "egg" ? "Contains egg" : "Vegetarian";
  return span;
}

function cuisineImage(cuisine) {
  return CUISINE_IMAGES[(cuisine || "").toLowerCase()] || "bowl.svg";
}

function setEngineStatus(info) {
  const pill = $("engine-badge");
  const label = $("engine-label");
  if (!info) return;
  pill.classList.remove("live", "fallback");
  const engine = info.active_provider || info.provider;
  if (["backend", "guardrail", "backend-confirm"].includes(engine)) {
    label.textContent = engine === "backend-confirm" ? "Checkout" : "Order checks";
    pill.title = info.model || info.active_model || "Server checks";
  } else if (engine === "fallback" || info.is_fallback) {
    pill.classList.add("fallback");
    label.textContent = "Fallback parser";
    pill.title = info.fallback_reason || "Using deterministic rule-based parser";
  } else {
    pill.classList.add("live");
    const prov = info.active_provider || info.provider || "LLM";
    label.textContent = prov.charAt(0).toUpperCase() + prov.slice(1) + " AI";
    pill.title = `Active: ${prov} (${info.active_model || info.model || ""})`;
  }
}

async function fetchStatus() {
  try {
    const info = await api("status", undefined, "GET");
    setEngineStatus(info);
  } catch {
    $("engine-label").textContent = "Offline";
  }
}

function updateMealEyebrow() {
  const h = new Date().getHours();
  let label = "Evening Dining";
  if (h >= 5 && h < 11) label = "Breakfast Picks";
  else if (h >= 11 && h < 15) label = "Lunch Ordering";
  else if (h >= 15 && h < 18) label = "Evening Snacks";
  else if (h >= 23 || h < 5) label = "Late Night Cravings";
  const el = $("meal-eyebrow");
  if (el) el.textContent = label + (profile ? " · " + profile.city : "");
}

function authModal(signup = false) {
  const box = openModal(signup ? "Create account" : "Sign in");
  const f = node("form", box);
  f.innerHTML =
    '<label>Email<input required name="email" type="email" autocomplete="email"></label>' +
    '<label>Password<input required name="password" type="password" minlength="8" autocomplete="' +
    (signup ? "new-password" : "current-password") +
    '" placeholder="At least 8 characters"></label>' +
    '<button class="btn-primary full-btn">' +
    (signup ? "Create account" : "Sign in") +
    "</button>";
  const toggleRow = node("div", box, "", "order-actions");
  btn(
    toggleRow,
    signup ? "Already have an account? Sign in" : "New here? Create an account",
    () => authModal(!signup),
    "link-btn",
  );
  f.onsubmit = async (e) => {
    e.preventDefault();
    try {
      const body = Object.fromEntries(new FormData(f));
      if (signup) body.profile = profile;
      const res = await api(signup ? "signup" : "login", body);
      sessionStorage.token = res.token;
      sessionStorage.member = "1";
      location.reload();
    } catch (err) {
      showError(err);
    }
  };
}

function preferencesModal() {
  const box = openModal("Delivery & safety settings");
  const f = node("form", box);
  f.innerHTML =
    '<div class="modal-form-row">' +
    '<label>City<select name="city"></select></label>' +
    '<label>Diet<select name="diet"></select></label>' +
    "</div>" +
    '<label>Delivery address<input name="address" required maxlength="180"></label>' +
    '<label>Default soft budget (₹)<input name="budget" type="number" min="1" max="100000" required></label>' +
    "<fieldset><legend>Exclude allergens</legend></fieldset>" +
    '<details class="trace modal-details"><summary>Optional GPS coordinates for ETA</summary>' +
    '<div class="modal-form-row modal-details-body">' +
    '<label>Latitude<input type="number" step="any" name="lat"></label>' +
    '<label>Longitude<input type="number" step="any" name="lng"></label>' +
    "</div></details>" +
    '<p class="muted modal-note">Saving changes clears your cart and invalidates any pending order confirmation.</p>' +
    '<button class="btn-primary full-btn">Save preferences</button>';

  for (const c of ["Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"]) {
    node("option", f.elements.city, c).value = c;
  }
  for (const k in DIET_LABELS) {
    node("option", f.elements.diet, DIET_LABELS[k]).value = k;
  }
  for (const k in profile) {
    if (f.elements[k]) f.elements[k].value = profile[k] ?? "";
  }
  const fs = f.querySelector("fieldset");
  for (const a of ["peanut", "tree_nut", "dairy", "egg", "gluten", "soy", "shellfish"]) {
    const lbl = node("label", fs);
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.name = "allergens";
    cb.value = a;
    cb.checked = profile.allergens.includes(a);
    lbl.append(cb);
    lbl.append(document.createTextNode(a.replace("_", " ")));
  }

  f.onsubmit = async (e) => {
    e.preventDefault();
    const fd = new FormData(f);
    const body = Object.fromEntries(fd);
    body.allergens = fd.getAll("allergens");
    body.budget = Number(body.budget);
    body.lat = body.lat ? Number(body.lat) : null;
    body.lng = body.lng ? Number(body.lng) : null;
    try {
      await api("profile", body, "PUT");
      location.reload();
    } catch (err) {
      showError(err);
    }
  };

  if (sessionStorage.member) {
    const out = node("div", box, "", "order-actions");
    btn(
      out,
      "Sign out",
      async () => {
        try {
          await api("logout", {});
        } catch {
          // ignore
        }
        sessionStorage.clear();
        location.reload();
      },
      "btn-ghost",
    );
  }
}

function renderPrefTags() {
  const host = $("tags");
  host.replaceChildren();
  node("span", host, DIET_LABELS[profile.diet] || profile.diet, "pref-tag");
  node("span", host, `₹${profile.budget} budget`, "pref-tag");
  for (const a of profile.allergens) {
    node("span", host, `No ${a.replace("_", " ")}`, "pref-tag warn");
  }
  $("city").textContent = profile.city;
  $("addr-mini").textContent = `${profile.address}, ${profile.city}`;
  updateMealEyebrow();
}

function toggleMobileCart(open) {
  const show = typeof open === "boolean" ? open : !$("side").classList.contains("open");
  $("side").classList.toggle("open", show);
  $("cart-backdrop").hidden = !show;
}

async function refreshCart() {
  cart = await tool("view_cart");
  const count = cart.items.reduce((acc, d) => acc + d.quantity, 0);
  $("count").textContent = `${count} item${count === 1 ? "" : "s"}`;
  $("badge").textContent = String(count);
  $("total").textContent = `₹${cart.total}`;
  $("review").disabled = !count || busy;
  $("clear-cart-btn").hidden = !count;
  $("empty").hidden = !!count;
  $("cart-rest").textContent = count
    ? `${cart.restaurant} · ${cart.eta_minutes} min`
    : "Select dishes from one restaurant";

  const budgetWrap = $("budget-bar-wrap");
  budgetWrap.hidden = !count;
  if (count) {
    const pct = Math.min(100, Math.round((cart.total / Math.max(1, cart.budget)) * 100));
    $("budget-used-label").textContent = cart.over_budget
      ? `₹${cart.total} — exceeds ₹${cart.budget} budget`
      : `₹${cart.total} of ₹${cart.budget} budget`;
    $("eta-label").textContent = `${cart.eta_minutes} min`;
    const fill = $("budget-fill");
    fill.style.width = `${pct}%`;
    fill.classList.toggle("over", cart.over_budget);
  }

  const lines = $("lines");
  lines.replaceChildren();
  for (const d of cart.items) {
    const row = node("div", lines, "", "cart-line");
    const info = node("div", row, "", "cart-line-info");
    const title = node("div", info, "", "cart-line-name");
    title.append(fssaiDot(d.veg_type));
    node("span", title, d.name);
    node("div", info, `₹${d.price} × ${d.quantity} = ₹${d.price * d.quantity}`, "cart-line-price");

    const step = node("div", row, "", "stepper");
    const updateQty = async (nextQty) => {
      if (busy) return;
      try {
        await tool("update_cart", { dish_id: d.id, quantity: nextQty });
        await refreshCart();
      } catch (err) {
        showError(err);
      }
    };
    btn(step, "−", () => updateQty(d.quantity - 1));
    node("span", step, String(d.quantity));
    btn(step, "+", () => updateQty(d.quantity + 1));
  }
}

function renderDishCards(parent, dishes) {
  const grid = node("div", parent, "", "dish-grid");
  for (const d of dishes) {
    const card = node("article", grid, "", "dish-card");
    const media = node("div", card, "", "dish-media");
    const img = document.createElement("img");
    img.src = cuisineImage(d.cuisine);
    img.alt = `${d.cuisine || "Food"} illustrative image`;
    img.loading = "lazy";
    img.onerror = () => {
      img.src = "bowl.svg";
    };
    media.append(img);
    node("span", media, "Illustrative", "media-cap");
    node("span", media, `${d.eta_minutes} min`, "eta-chip");

    const body = node("div", card, "", "dish-body");
    const top = node("div", body, "", "dish-top");
    const diet = node("span", top, "", "diet-badge");
    diet.append(fssaiDot(d.veg_type));
    node("span", diet, d.veg_type === "veg" ? "Veg" : d.veg_type === "egg" ? "Egg" : "Non-veg");
    node("span", top, `★ ${Number(d.rating).toFixed(1)}`, "rating-pill");

    node("div", body, d.name, "dish-name");
    node("div", body, `${d.restaurant_name} · ${d.cuisine}`, "dish-rest");

    const attrs = node("div", body, "", "dish-attrs");
    const meter = node("span", attrs, "", "spice-meter");
    meter.title = `Spice level ${d.spice_level} of 5`;
    for (let i = 1; i <= 5; i++) {
      node("span", meter, "", "spice-dot" + (i <= d.spice_level ? " on" : ""));
    }
    if (d.jain_friendly) node("span", attrs, "Jain", "mini-tag jain");
    for (const a of d.allergens || []) {
      node("span", attrs, a.replace("_", " "), "mini-tag allergen");
    }

    const foot = node("div", body, "", "dish-foot");
    node("span", foot, `₹${d.price}`, "dish-price");
    const addBtn = btn(
      foot,
      "Add +",
      async () => {
        if (busy) return;
        addBtn.disabled = true;
        try {
          await tool("add_to_cart", { dish_id: d.id, quantity: 1 });
          await refreshCart();
          toast(`Added ${d.name} to cart`);
        } catch (err) {
          showError(err);
        } finally {
          addBtn.disabled = false;
        }
      },
      "add-btn",
    );
  }
}

function renderPreviewCard(parent, p) {
  const card = node("div", parent, "", "preview-card");
  node("h4", card, `Order preview · ${p.restaurant}`);
  const list = node("div", card, "", "preview-lines");
  for (const item of p.items) {
    const line = node("div", list, "", "preview-line");
    node("span", line, `${item.quantity} × ${item.name}`);
    node("strong", line, `₹${item.price * item.quantity}`);
  }
  const foot = node("div", card, "", "preview-foot");
  node("span", foot, `Total (${p.eta_minutes} min)`);
  node("span", foot, `₹${p.total}`);
  node("div", card, `Delivering to ${p.address}`, "muted");
  if (p.requires_extra_confirmation) {
    node(
      "div",
      card,
      "Extra confirmation required: order exceeds ₹2,000 or your saved budget.",
      "preview-warn",
    );
  }
}

function buildTimelineElement(order) {
  const card = document.createElement("div");
  card.className = "timeline-card";
  const head = node("div", card, "", "timeline-head");
  node("strong", head, `${order.cart.restaurant} · ₹${order.cart.total}`);
  const badge = node(
    "span",
    head,
    STAGE_LABELS[order.status] || order.status,
    "stage-badge" + (order.status === "CANCELLED" ? " cancelled" : ""),
  );
  if (order.status !== "CANCELLED") {
    const curIdx = Math.max(0, STAGES.indexOf(order.status));
    const steps = node("div", card, "", "steps");
    STAGES.forEach((stage, i) => {
      const s = node(
        "div",
        steps,
        "",
        "step-node" + (i < curIdx ? " done" : i === curIdx ? " active" : ""),
      );
      node("div", s, "", "step-dot");
      node("span", s, STAGE_LABELS[stage]);
    });
  } else {
    node("p", card, "This order was cancelled before preparation started.", "muted");
    badge.textContent = "Cancelled";
  }
  return card;
}

function updateLiveSidebar(order) {
  const card = $("live-order-card");
  const body = $("live-order-body");
  card.hidden = false;
  body.replaceChildren();
  const idx = Math.max(0, STAGES.indexOf(order.status));
  const pct = order.status === "CANCELLED" ? 0 : Math.round(((idx + 1) / STAGES.length) * 100);
  node(
    "div",
    body,
    `${order.cart.restaurant} · ${STAGE_LABELS[order.status] || order.status}`,
    "live-mini-text",
  );
  const track = node("div", body, "", "live-mini-bar");
  const fill = node("div", track, "", "live-mini-fill");
  fill.style.width = `${pct}%`;
}

function upsertTimeline(order) {
  const existing = liveTimelines.get(order.order_id);
  const fresh = buildTimelineElement(order);
  if (existing && existing.isConnected) {
    existing.replaceWith(fresh);
  } else {
    $("welcome").hidden = true;
    const row = node("div", $("feed"), "", "msg-row");
    row.append(fresh);
  }
  liveTimelines.set(order.order_id, fresh);
  updateLiveSidebar(order);
  scrollBottom();
}

async function readSSE(res, onEvent) {
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  let buf = "";
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += value;
    const lines = buf.split("\n");
    buf = lines.pop();
    for (const line of lines) {
      if (line.startsWith("data: ")) {
        onEvent(JSON.parse(line.slice(6)));
      }
    }
  }
}

async function watchOrder(order) {
  updateLiveSidebar(order);
  if (watches.has(order.order_id)) return;
  watches.set(order.order_id, order.status);
  const finished = () => ["CANCELLED", "DELIVERED"].includes(watches.get(order.order_id));
  let failures = 0;
  try {
    while (!finished() && failures < 5) {
      try {
        const res = await api("live/" + order.order_id, undefined, "GET");
        let received = false;
        await readSSE(res, ({ value: o }) => {
          received = true;
          if (watches.get(o.order_id) !== o.status) {
            watches.set(o.order_id, o.status);
            upsertTimeline(o);
          } else {
            updateLiveSidebar(o);
          }
        });
        failures = received ? 0 : failures + 1;
      } catch {
        failures++;
      }
      if (!finished()) await new Promise(resolve => setTimeout(resolve, 1000 * 2 ** failures));
    }
  } finally {
    watches.delete(order.order_id);
  }
}

async function ask(text) {
  const prompt = (text || "").trim();
  if (!prompt || busy) return;
  busy = true;
  toggleMobileCart(false);
  $("send").disabled = true;
  $("review").disabled = true;
  $("message").value = "";
  $("welcome").hidden = true;
  document.querySelectorAll(".action-row").forEach((el) => el.remove());

  const userRow = node("div", $("feed"), "", "msg-row user");
  node("div", userRow, prompt, "bubble me");

  const botRow = node("div", $("feed"), "", "msg-row");
  const trace = document.createElement("details");
  trace.className = "trace";
  const summary = node("summary", trace, "Checking menu & safety rules…");
  const traceList = node("div", trace, "", "trace-list");
  botRow.append(trace);

  const skel = node("div", botRow, "", "skeleton");
  node("div", skel, "", "skel-line");
  node("div", skel, "", "skel-line med");
  node("div", skel, "", "skel-line short");

  let replyBubble = null;
  let toolCount = 0;
  let metaInfo = null;
  let pendingDishes = null;
  let pendingPreview = null;
  scrollBottom();

  try {
    const res = await api("chat", { text: prompt }, "POST");
    await readSSE(res, ({ type, value }) => {
      if (type === "meta") {
        metaInfo = value;
        setEngineStatus({
          is_fallback: value.provider === "fallback",
          active_provider: value.provider,
          active_model: value.model,
          fallback_reason: value.fallback_reason,
        });
      } else if (type === "tool") {
        toolCount++;
        summary.textContent = `MCP tool activity (${toolCount} call${toolCount > 1 ? "s" : ""})`;
        const item = node("div", traceList, "", "trace-item");
        node("span", item, value.name, "trace-name");
        node("span", item, JSON.stringify(value.args || {}));
        if (value.ms !== undefined) node("span", item, `${value.ms}ms`, "trace-ms");
      } else if (type === "dishes") {
        pendingDishes = value;
      } else if (type === "preview") {
        pendingPreview = value;
      } else if (type === "order") {
        upsertTimeline(value);
        watchOrder(value);
      } else if (type === "text" || type === "error") {
        if (!replyBubble) {
          skel.remove();
          replyBubble = node("div", botRow, "", "bubble " + (type === "error" ? "error" : "bot"));
        }
        replyBubble.textContent += value;
        scrollBottom();
      }
    });

    if (skel.isConnected) skel.remove();
    if (!toolCount) trace.remove();

    if (pendingPreview) renderPreviewCard(botRow, pendingPreview);
    if (pendingDishes && pendingDishes.length) renderDishCards(botRow, pendingDishes);

    if (replyBubble && !replyBubble.classList.contains("error")) {
      const metaRow = node("div", botRow, "", "bubble-meta");
      if (metaInfo) {
        const tag = metaInfo.provider === "fallback"
          ? "Rule-based fallback"
          : `${metaInfo.provider} · ${metaInfo.model}`;
        const pill = node("span", metaRow, tag, "meta-tag" + (metaInfo.fallback ? " fallback" : ""));
        if (metaInfo.fallback_reason) pill.title = metaInfo.fallback_reason;
        if (metaInfo.usage && (metaInfo.usage.input_tokens || metaInfo.usage.output_tokens)) {
          node(
            "span",
            metaRow,
            `${metaInfo.usage.input_tokens + metaInfo.usage.output_tokens} tok`,
          );
        }
      }
      const spoken = replyBubble.textContent.trim();
      btn(metaRow, "Listen", () => speakText(spoken), "speak-btn");
      if (ttsEnabled) speakText(spoken);

      if (spoken.includes("Say “try that”")) {
        const row = node("div", botRow, "", "action-row");
        btn(row, "Preview alternative", () => ask("try that"), "action-btn confirm");
      }
      if (/reply yes/i.test(spoken)) {
        const row = node("div", botRow, "", "action-row");
        btn(row, "Yes, confirm order", () => ask("yes"), "action-btn confirm");
        btn(row, "No, keep editing", () => ask("no"), "action-btn");
      }
    }
  } catch (err) {
    if (skel.isConnected) skel.remove();
    if (!toolCount) trace.remove();
    const errEl = node("div", botRow, `Could not reach Genie: ${err.message}`, "bubble error");
    const row = node("div", botRow, "", "action-row");
    btn(row, "Retry", () => {
      errEl.parentElement.remove();
      ask(prompt);
    }, "action-btn");
  } finally {
    busy = false;
    $("send").disabled = false;
    await refreshCart();
    scrollBottom();
  }
}

async function ordersModal() {
  const box = openModal("Your orders");
  try {
    const { result } = await tool("order_history");
    if (!result.length) {
      node("p", box, "No orders placed yet. Ask Genie to find a meal!", "muted");
      return;
    }
    for (const o of result) {
      const card = node("div", box, "", "order-card");
      const head = node("div", card, "", "order-card-head");
      node("strong", head, `${o.cart.restaurant} · ₹${o.cart.total}`);
      node(
        "span",
        head,
        STAGE_LABELS[o.status] || o.status,
        "stage-badge" + (o.status === "CANCELLED" ? " cancelled" : ""),
      );
      node(
        "p",
        card,
        `${o.cart.items.map((d) => `${d.quantity} × ${d.name}`).join(", ")}`,
        "order-items-txt",
      );
      node(
        "div",
        card,
        new Date(o.created * 1000).toLocaleString(),
        "muted",
      );
      const actions = node("div", card, "", "order-actions");
      if (["PLACED", "ACCEPTED"].includes(o.status)) {
        btn(
          actions,
          "Cancel order",
          async () => {
            try {
              await tool("cancel_order", { order_id: o.order_id });
              toast("Order cancelled");
              ordersModal();
            } catch (err) {
              showError(err);
            }
          },
          "btn-ghost",
        );
      }
      if (o.status !== "CANCELLED") {
        btn(
          actions,
          "Track live",
          () => {
            $("modal").close();
            upsertTimeline(o);
            watchOrder(o);
          },
          "action-btn",
        );
      }
    }
    if (result.some((o) => o.status !== "CANCELLED")) {
      btn(
        box,
        "Preview my usual",
        () => {
          $("modal").close();
          ask("order my usual");
        },
        "btn-primary",
      );
    }
  } catch (err) {
    showError(err);
  }
}

async function groupOrderModal(existingCode = null) {
  const box = openModal("Group order");
  if (!existingCode) {
    node(
      "p",
      box,
      `Share a secure invite link so friends in ${profile.city} can add dishes from one restaurant. When you import into your cart, your diet & allergen rules are re-checked.`,
      "muted",
    );
    const f = node("form", box, "", "modal-form-top");
    f.innerHTML =
      '<label>Group title<input name="title" required maxlength="80" value="Team lunch"></label>' +
      '<button class="btn-primary full-btn">Create invite link</button>';
    f.onsubmit = async (e) => {
      e.preventDefault();
      try {
        const created = await api("group", { title: f.elements.title.value }, "POST");
        groupOrderModal(created.code);
      } catch (err) {
        showError(err);
      }
    };
    return;
  }

  try {
    const g = await api(`group/${existingCode}`, undefined, "GET");
    node("strong", box, `${g.title} · ${g.city}`);
    const shareUrl = `${location.origin}/?group=${encodeURIComponent(g.code)}`;
    const shareRow = node("div", box, "", "share-box");
    const inp = document.createElement("input");
    inp.readOnly = true;
    inp.value = shareUrl;
    shareRow.append(inp);
    btn(
      shareRow,
      "Copy link",
      async () => {
        try {
          await navigator.clipboard.writeText(shareUrl);
          toast("Invite link copied");
        } catch {
          inp.select();
          toast("Select and copy the link");
        }
      },
      "btn-ghost",
    );

    const list = node("div", box);
    if (!g.items.length) {
      node("p", list, "No items added yet. Share the link or add a dish below.", "muted");
    } else {
      node("p", list, `${g.restaurant_name} · Total ₹${g.total}`, "muted");
      for (const item of g.items) {
        const row = node("div", list, "", "cart-line");
        const info = node("div", row, "", "cart-line-info");
        node("div", info, `${item.member}: ${item.quantity} × ${item.name}`, "cart-line-name");
        node("div", info, `₹${item.subtotal}`, "cart-line-price");
        btn(
          row,
          "Remove",
          async () => {
            await api(
              `group/${g.code}/items`,
              { member: item.member, dish_id: item.dish_id },
              "DELETE",
            );
            groupOrderModal(g.code);
          },
          "link-btn",
        );
      }
    }

    const addForm = node("form", box, "", "modal-form-top");
    addForm.innerHTML =
      '<div class="modal-form-row">' +
      '<label>Your name<input name="member" required maxlength="40" placeholder="e.g. Ananya"></label>' +
      '<label>Dish ID (e.g. D0001)<input name="dish_id" required placeholder="D0001"></label>' +
      "</div>" +
      '<button class="btn-ghost full-btn">Add dish to group</button>';
    addForm.onsubmit = async (e) => {
      e.preventDefault();
      try {
        await api(
          `group/${g.code}/items`,
          {
            member: addForm.elements.member.value,
            dish_id: addForm.elements.dish_id.value.trim().toUpperCase(),
            quantity: 1,
          },
          "POST",
        );
        groupOrderModal(g.code);
      } catch (err) {
        showError(err);
      }
    };

    if (g.items.length) {
      const actions = node("div", box, "", "order-actions");
      btn(
        actions,
        "Import into my cart",
        async () => {
          try {
            const res = await api(`group/${g.code}/import`, {}, "POST");
            $("modal").close();
            await refreshCart();
            toast(
              res.skipped.length
                ? `Imported ${res.added} dish(es), skipped ${res.skipped.length} unsafe/incompatible item(s)`
                : `Imported ${res.added} dish(es) into your cart`,
              3600,
            );
          } catch (err) {
            showError(err);
          }
        },
        "btn-primary accent",
      );
    }
  } catch (err) {
    showError(err);
  }
}

function setupVoice() {
  const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
  const voiceBtn = $("voice-btn");
  if (!SpeechRec) {
    voiceBtn.hidden = true;
    return;
  }
  recognition = new SpeechRec();
  recognition.lang = "en-IN";
  recognition.interimResults = false;
  recognition.maxAlternatives = 1;
  recognition.onresult = (event) => {
    const transcript = event.results?.[0]?.[0]?.transcript || "";
    if (transcript) {
      $("message").value = transcript;
      ask(transcript);
    }
  };
  recognition.onerror = () => {
    listening = false;
    voiceBtn.classList.remove("active");
    toast("Voice input unavailable or permission denied");
  };
  recognition.onend = () => {
    listening = false;
    voiceBtn.classList.remove("active");
  };
  voiceBtn.onclick = () => {
    if (busy) return;
    if (listening) {
      recognition.stop();
      return;
    }
    listening = true;
    voiceBtn.classList.add("active");
    try {
      recognition.start();
      toast("Listening… speak your order");
    } catch {
      listening = false;
      voiceBtn.classList.remove("active");
    }
  };
}

async function resetConversation() {
  try {
    await api("chat/reset", {}, "POST");
  } catch {
    // ignore
  }
  $("feed").replaceChildren();
  $("welcome").hidden = false;
  liveTimelines.clear();
  toggleMobileCart(false);
}

async function start() {
  renderIcons();
  setupVoice();
  await fetchStatus();

  if (!token) {
    const created = await api("eval/token", {}, "POST");
    token = sessionStorage.token = created.token;
  }
  profile = await api("profile", undefined, "GET");
  renderPrefTags();

  if (sessionStorage.member) {
    $("account").querySelector("span").textContent = "Profile";
  }

  $("account").onclick = () => (sessionStorage.member ? preferencesModal() : authModal(false));
  $("edit").onclick = preferencesModal;
  $("location").onclick = preferencesModal;
  $("history").onclick = ordersModal;
  $("open-orders-mini").onclick = ordersModal;
  $("group-btn").onclick = () => groupOrderModal();
  $("home").onclick = resetConversation;
  $("new-chat").onclick = resetConversation;
  $("mobile-cart").onclick = () => toggleMobileCart();
  $("closecart").onclick = () => toggleMobileCart(false);
  $("cart-backdrop").onclick = () => toggleMobileCart(false);
  $("review").onclick = () => ask("preview");
  $("clear-cart-btn").onclick = async () => {
    if (busy) return;
    try {
      await tool("clear_cart");
      await refreshCart();
      toast("Cart cleared");
    } catch (err) {
      showError(err);
    }
  };
  $("tts-toggle").onclick = () => {
    ttsEnabled = !ttsEnabled;
    $("tts-toggle").classList.toggle("active", ttsEnabled);
    $("tts-toggle").setAttribute("aria-pressed", String(ttsEnabled));
    toast(ttsEnabled ? "Read-aloud enabled" : "Read-aloud disabled");
    if (!ttsEnabled && "speechSynthesis" in window) window.speechSynthesis.cancel();
  };
  $("compose").onsubmit = (e) => {
    e.preventDefault();
    ask($("message").value);
  };
  document.querySelectorAll("[data-ask]").forEach((el) => {
    el.onclick = () => ask(el.dataset.ask);
  });

  await refreshCart();
  const { result: orders } = await tool("order_history");
  for (const o of orders) {
    if (!["DELIVERED", "CANCELLED"].includes(o.status)) {
      watchOrder(o);
    }
  }

  const groupParam = new URLSearchParams(location.search).get("group");
  if (groupParam) {
    groupOrderModal(groupParam);
  }
}

start().catch(showError);
