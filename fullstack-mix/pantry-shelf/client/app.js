/* Pantry Shelf client: one page, plain fetch, no build step. */

const API = "/api";
const STATUS_LABEL = {
  expired: "expired",
  soon: "soon",
  fresh: "fresh",
  no_expiry: "no date",
  empty: "empty",
};

const el = {
  stats: document.getElementById("stats"),
  expiring: document.getElementById("expiring"),
  shelf: document.getElementById("shelf"),
  today: document.getElementById("today-label"),
  toast: document.getElementById("toast"),
  form: document.getElementById("item-form"),
  name: document.getElementById("item-name"),
  unit: document.getElementById("item-unit"),
};

let toastTimer = null;

function toast(message, bad = false) {
  el.toast.textContent = message;
  el.toast.classList.toggle("bad", bad);
  el.toast.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    el.toast.hidden = true;
  }, bad ? 5200 : 2600);
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (char) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  })[char]);
}

async function request(path, options = {}) {
  const response = await fetch(API + path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(payload.error || `request failed (${response.status})`);
  }
  return payload;
}

/* ---------------------------------------------------------------- render */

function renderStats(board) {
  const waste = board.waste;
  const cards = [
    { label: "items", value: board.counts.items, tone: "" },
    { label: "expiring soon", value: board.counts.soon, tone: board.counts.soon ? "warn" : "" },
    { label: "items expired", value: board.counts.expired, tone: board.counts.expired ? "alarm" : "" },
    { label: "waste, last 30 days", value: `${waste.percent}%`, tone: waste.percent >= 20 ? "alarm" : "" },
  ];
  el.stats.innerHTML = cards
    .map(
      (card) => `
      <div class="stat">
        <span class="stat-label">${card.label}</span>
        <span class="stat-value ${card.tone}">${escapeHtml(card.value)}</span>
      </div>`
    )
    .join("");
}

function renderExpiring(board) {
  if (!board.expiring.length) {
    el.expiring.innerHTML = '<li class="none">Nothing is near its date.</li>';
    return;
  }
  el.expiring.innerHTML = board.expiring
    .map((row) => {
      const when =
        row.days_left < 0
          ? `${Math.abs(row.days_left)} d overdue`
          : row.days_left === 0
            ? "today"
            : `in ${row.days_left} d`;
      return `<li>
        <span class="who">${escapeHtml(row.name)}</span>
        <span class="when">${escapeHtml(row.remaining)} ${escapeHtml(row.unit)} · ${when} · ${escapeHtml(row.expires_on)}</span>
      </li>`;
    })
    .join("");
}

function renderBar(stock) {
  const total = stock.total || 1;
  return ["expired", "soon", "fresh", "no_expiry"]
    .filter((bucket) => stock[bucket])
    .map(
      (bucket) =>
        `<span class="${bucket}" style="width:${(stock[bucket] / total) * 100}%"></span>`
    )
    .join("");
}

function renderBatches(item) {
  if (!item.batches.length) {
    return '<li><span class="left">No stock</span><span>add a batch below</span></li>';
  }
  return item.batches
    .map((batch) => {
      const when = batch.expires_on
        ? `${escapeHtml(batch.expires_on)}${batch.days_left < 0 ? " (overdue)" : ""}`
        : "no expiry";
      return `<li>
        <span class="left">${escapeHtml(batch.remaining)} ${escapeHtml(item.unit)}</span>
        <span>${when}</span>
      </li>`;
    })
    .join("");
}

function renderCard(item) {
  const status = item.status;
  const stock = item.stock;
  return `
    <article class="card status-${status}" data-id="${escapeHtml(item.id)}">
      <div class="card-head">
        <div>
          <h3 class="card-title">${escapeHtml(item.name)}</h3>
          <span class="card-total">${escapeHtml(stock.total)} ${escapeHtml(item.unit)} on the shelf</span>
        </div>
        <span class="badge ${status === "empty" ? "" : status}">${escapeHtml(STATUS_LABEL[status] || status)}</span>
      </div>
      <div class="bar" aria-hidden="true">${renderBar(stock)}</div>
      <ul class="batches">${renderBatches(item)}</ul>
      <div class="actions">
        <input type="number" min="1" step="1" value="${Math.max(1, Math.min(stock.total || 1, 100))}"
               aria-label="Quantity for ${escapeHtml(item.name)}" data-role="qty" />
        <button type="button" class="primary" data-action="consume">Use</button>
        <button type="button" data-action="discard">Discard</button>
        <button type="button" class="ghost" data-action="delete" title="Delete item">✕</button>
      </div>
      <div class="actions">
        <input type="date" data-role="expiry" aria-label="Expiry for the new batch of ${escapeHtml(item.name)}" />
        <button type="button" data-action="restock">Restock</button>
      </div>
    </article>`;
}

function render(board) {
  el.today.textContent = `as of ${board.today} · "soon" means within ${board.warn_days} days`;
  renderStats(board);
  renderExpiring(board);
  if (!board.items.length) {
    el.shelf.innerHTML =
      '<p class="empty">The shelf is empty. Add your first item above.</p>';
    return;
  }
  el.shelf.innerHTML = board.items.map(renderCard).join("");
}

/* ----------------------------------------------------------------- data */

async function refresh() {
  try {
    render(await request("/items"));
  } catch (error) {
    toast(`Could not load the shelf: ${error.message}`, true);
  }
}

function quantityOf(card) {
  const input = card.querySelector('[data-role="qty"]');
  const value = Number.parseInt(input.value, 10);
  if (!Number.isInteger(value) || value <= 0) {
    toast("Quantity must be a whole number above zero.", true);
    return null;
  }
  return value;
}

async function act(card, action) {
  const id = card.dataset.id;
  const buttons = card.querySelectorAll("button");
  buttons.forEach((button) => {
    button.disabled = true;
  });
  try {
    if (action === "delete") {
      if (!window.confirm("Delete this item and its whole history?")) {
        return;
      }
      await request(`/items/${encodeURIComponent(id)}`, { method: "DELETE" });
      toast("Item deleted.");
    } else if (action === "consume" || action === "discard") {
      const quantity = quantityOf(card);
      if (quantity === null) {
        return;
      }
      const result = await request(`/items/${encodeURIComponent(id)}/${action}`, {
        method: "POST",
        body: JSON.stringify({ quantity }),
      });
      const verb = action === "consume" ? "Used" : "Discarded";
      toast(
        `${verb} ${result.quantity} across ${result.batches_touched} batch${result.batches_touched === 1 ? "" : "es"}.`
      );
    } else if (action === "restock") {
      const expiry = card.querySelector('[data-role="expiry"]').value;
      const quantity = quantityOf(card);
      if (quantity === null) {
        return;
      }
      await request(`/items/${encodeURIComponent(id)}/batches`, {
        method: "POST",
        body: JSON.stringify({ quantity, expires_on: expiry || null }),
      });
      toast(`Added ${quantity}.`);
    }
  } catch (error) {
    toast(error.message, true);
  } finally {
    buttons.forEach((button) => {
      button.disabled = false;
    });
    await refresh();
  }
}

/* --------------------------------------------------------------- events */

el.form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const name = el.name.value.trim();
  if (!name) {
    return;
  }
  try {
    await request("/items", {
      method: "POST",
      body: JSON.stringify({ name, unit: el.unit.value }),
    });
    el.name.value = "";
    el.name.focus();
    toast(`${name} added.`);
    await refresh();
  } catch (error) {
    toast(error.message, true);
  }
});

el.shelf.addEventListener("click", (event) => {
  const button = event.target.closest("button[data-action]");
  if (!button) {
    return;
  }
  const card = button.closest(".card");
  if (card) {
    act(card, button.dataset.action);
  }
});

refresh();
