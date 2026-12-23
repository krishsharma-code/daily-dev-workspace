/* Bid Box front end: talk to /api, render lots, keep the clocks honest. */

const state = {
  lots: [],
  fetchedAt: 0,
  me: localStorage.getItem("bidbox.me") || "",
};

const el = {
  board: document.getElementById("board"),
  empty: document.getElementById("empty"),
  notice: document.getElementById("notice"),
  me: document.getElementById("me"),
  loadExample: document.getElementById("load-example"),
  refresh: document.getElementById("refresh"),
  newLot: document.getElementById("new-lot"),
};

/* ---------------------------------------------------------------- helpers */

function money(amount) {
  return "\u20b9" + Number(amount).toLocaleString("en-IN");
}

function clock(seconds) {
  if (seconds <= 0) return "closed";
  const d = Math.floor(seconds / 86400);
  const h = Math.floor((seconds % 86400) / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = seconds % 60;
  const pad = (n) => String(n).padStart(2, "0");
  if (d > 0) return `${d}d ${pad(h)}:${pad(m)}:${pad(s)}`;
  if (h > 0) return `${h}:${pad(m)}:${pad(s)}`;
  return `${pad(m)}:${pad(s)}`;
}

function say(text, tone = "") {
  el.notice.textContent = text;
  el.notice.className = "notice" + (tone ? " " + tone : "");
}

function handle(handle) {
  return handle.replace(/^(.{1,3}).*(@.*)$/, "$1\u2026$2");
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(payload.error || `HTTP ${response.status}`);
  return payload;
}

/* ----------------------------------------------------------------- render */

function secondsLeft(lot) {
  const drift = Math.floor((Date.now() - state.fetchedAt) / 1000);
  return Math.max(0, lot.seconds_left - drift);
}

function lotCard(lot) {
  const left = secondsLeft(lot);
  const closing = lot.status === "open" && left <= lot.extension_window_seconds;
  const card = document.createElement("article");
  card.dataset.lotId = lot.lot_id;
  card.className =
    "lot" +
    (closing ? " closing" : "") +
    (lot.status === "open" ? "" : " settled");

  const statusText =
    lot.status === "open"
      ? closing
        ? "closing"
        : "open"
      : lot.status === "sold"
      ? "sold"
      : "unsold";
  const statusClass =
    lot.status === "open" ? (closing ? "chip closing" : "chip") : `chip ${lot.status}`;

  const priceLabel =
    lot.status === "sold"
      ? `sold to ${lot.winner}`
      : lot.current_price > 0
      ? "current price"
      : "no bids yet";

  const head = document.createElement("div");
  head.className = "lot-head";
  head.innerHTML = `
    <h2>${escapeHtml(lot.title)}</h2>
    <span class="${statusClass}">${statusText}</span>`;
  card.append(head);

  const price = document.createElement("div");
  price.className = "price";
  price.innerHTML = `
    <span class="amount">${money(lot.current_price || lot.starting_price)}</span>
    <span class="label">${escapeHtml(priceLabel)}</span>`;
  card.append(price);

  const meta = document.createElement("div");
  meta.className = "meta";
  const reserve =
    lot.reserve_price === null
      ? "none"
      : `${money(lot.reserve_price)} ${lot.reserve_met ? "(met)" : "(not met)"}`;
  meta.innerHTML = `
    <div>Opens at <b>${money(lot.starting_price)}</b>, step <b>${money(lot.increment)}</b></div>
    <div>Reserve: <b>${escapeHtml(reserve)}</b></div>
    <div>Leader: <b>${lot.leader ? escapeHtml(handle(lot.leader)) : "nobody"}</b></div>
    <div>${
      lot.status === "open"
        ? `Closes in <b class="clock" data-clock>${clock(left)}</b>`
        : `Closed at <b>${lot.closes_at}</b>`
    }</div>
    <div>Extensions used: <b>${lot.extensions_used}</b> of ${lot.extensions_used + lot.extensions_left}</div>`;
  card.append(meta);

  if (lot.status === "open") {
    const form = document.createElement("form");
    form.className = "bid";
    form.innerHTML = `
      <input name="max_amount" type="number" min="${lot.next_minimum}" step="1"
             placeholder="max ${money(lot.next_minimum)}" required
             aria-label="Your ceiling in rupees">
      <button class="btn" type="submit">Bid</button>`;
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      placeBid(lot.lot_id, Number(form.max_amount.value));
    });
    card.append(form);
  }

  if (lot.bids.length) {
    const list = document.createElement("ul");
    list.className = "history";
    list.innerHTML = lot.bids
      .slice(0, 5)
      .map(
        (bid) => `
        <li>
          <span>${escapeHtml(handle(bid.bidder))}${
          bid.leads ? ' <span class="leads">leading</span>' : ""
        }</span>
          <span>${bid.placed_at.slice(11, 19)}Z</span>
        </li>`
      )
      .join("");
    card.append(list);
  }

  const foot = document.createElement("div");
  foot.className = "lot-foot";
  foot.innerHTML = `<span class="label">${lot.bid_count} bid${
    lot.bid_count === 1 ? "" : "s"
  } from ${lot.bidder_count} bidder${lot.bidder_count === 1 ? "" : "s"}</span>`;
  if (lot.status === "open") {
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "link-danger";
    remove.textContent = "Withdraw lot";
    remove.addEventListener("click", () => deleteLot(lot.lot_id));
    foot.append(remove);
  }
  card.append(foot);

  return card;
}

function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  }[ch]));
}

function render() {
  el.board.replaceChildren(...state.lots.map(lotCard));
  el.empty.hidden = state.lots.length > 0;
}

/* --------------------------------------------------------------- behaviour */

async function load() {
  try {
    const payload = await api("/api/board");
    state.lots = payload.lots;
    state.fetchedAt = Date.now();
    render();
  } catch (error) {
    say(`Could not load the board: ${error.message}`, "error");
  }
}

async function placeBid(lotId, maxAmount) {
  const bidder = (el.me.value || state.me).trim();
  if (!bidder) {
    say("Type who you are bidding as, in the box at the top.", "error");
    el.me.focus();
    return;
  }
  if (!Number.isFinite(maxAmount) || maxAmount <= 0) {
    say("A bid needs a whole number of rupees.", "error");
    return;
  }
  rememberMe(bidder);
  try {
    const payload = await api(`/api/lots/${lotId}/bids`, {
      method: "POST",
      body: JSON.stringify({ bidder, max_amount: maxAmount }),
    });
    const bid = payload.bid;
    const notes = [];
    if (bid.outbid) notes.push(`outbid ${handle(bid.outbid)}`);
    if (bid.extended) notes.push(`close pushed to ${bid.closes_at.slice(11, 19)}Z`);
    say(
      bid.leads
        ? `Your ceiling is the highest. Price is now ${money(payload.lot.current_price)}.${
            notes.length ? " (" + notes.join(", ") + ")" : ""
          }`
        : "Bid recorded, but you are not leading.",
      "good"
    );
    await load();
  } catch (error) {
    say(error.message, "error");
  }
}

async function deleteLot(lotId) {
  if (!window.confirm("Withdraw this lot? Its bids go with it.")) return;
  try {
    await api(`/api/lots/${lotId}`, { method: "DELETE" });
    say("Lot withdrawn.");
    await load();
  } catch (error) {
    say(error.message, "error");
  }
}

async function loadExample() {
  el.loadExample.disabled = true;
  try {
    await api("/api/example", { method: "POST" });
    say("Three lots are up. Bid early, or wait for the last minute.");
    await load();
  } catch (error) {
    say(error.message, "error");
  } finally {
    el.loadExample.disabled = false;
  }
}

async function createLot(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const data = Object.fromEntries(new FormData(form).entries());
  const minutes = Number(data.minutes || 10);
  const closesAt = new Date(Date.now() + minutes * 60_000)
    .toISOString()
    .replace(/\.\d{3}Z$/, "Z");
  const body = {
    title: data.title,
    starting_price: Number(data.starting_price),
    increment: Number(data.increment || 50),
    reserve_price: data.reserve_price ? Number(data.reserve_price) : null,
    extension_seconds: Number(data.extension_seconds || 60),
    closes_at: closesAt,
  };
  try {
    await api("/api/lots", { method: "POST", body: JSON.stringify(body) });
    form.reset();
    say("Lot is on the block.");
    await load();
  } catch (error) {
    say(error.message, "error");
  }
}

function rememberMe(value) {
  state.me = value;
  localStorage.setItem("bidbox.me", value);
}

/* ------------------------------------------------------------------ wiring */

el.me.value = state.me;
el.me.addEventListener("change", () => rememberMe(el.me.value.trim()));
el.loadExample.addEventListener("click", loadExample);
el.refresh.addEventListener("click", load);
el.newLot.addEventListener("submit", createLot);

/* Tick the countdowns locally between fetches, then re-read the board. */
setInterval(() => {
  let stale = false;
  for (const node of el.board.querySelectorAll("[data-clock]")) {
    const card = node.closest(".lot");
    const lot = state.lots.find((item) => item.lot_id === card.dataset.lotId);
    if (!lot) continue;
    const left = secondsLeft(lot);
    node.textContent = clock(left);
    if (left === 0) stale = true;
  }
  if (stale) load();
}, 1000);

setInterval(load, 15000);
load();
