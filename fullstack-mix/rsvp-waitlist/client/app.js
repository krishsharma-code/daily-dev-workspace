/* RSVP & Waitlist — vanilla JS, no build step.
 *
 * The server owns every rule (who holds a seat, who waits, when a hold runs
 * out); this file only renders what /api/board says and posts the four actions.
 */

const POLL_MS = 5000;

const state = {
  board: null,
  skewMs: 0, // browser clock minus server clock
  selected: null,
  busy: false,
};

const el = {
  events: document.getElementById("events"),
  status: document.getElementById("status"),
  empty: document.getElementById("empty"),
  createForm: document.getElementById("create-form"),
  refresh: document.getElementById("refresh"),
  loadExample: document.getElementById("load-example"),
};

/* ------------------------------------------------------------------ */
/* Plumbing                                                            */
/* ------------------------------------------------------------------ */

async function api(path, { method = "GET", body } = {}) {
  const response = await fetch(path, {
    method,
    headers: body ? { "Content-Type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(payload.error || `request failed (${response.status})`);
  }
  return payload;
}

function say(message, kind = "info") {
  el.status.textContent = message || "";
  el.status.dataset.kind = kind;
  if (!message) return;
  window.clearTimeout(say.timer);
  say.timer = window.setTimeout(() => {
    el.status.textContent = "";
  }, 6000);
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (character) => {
    switch (character) {
      case "&":
        return "&amp;";
      case "<":
        return "&lt;";
      case ">":
        return "&gt;";
      case '"':
        return "&quot;";
      default:
        return "&#39;";
    }
  });
}

function serverNow() {
  return Date.now() - state.skewMs;
}

function clock(instant) {
  if (!instant) return "";
  return new Date(instant).toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
  });
}

function minutesLeft(instant) {
  const left = Date.parse(instant) - serverNow();
  if (!Number.isFinite(left)) return "";
  const minutes = Math.ceil(left / 60000);
  return minutes <= 0 ? "any moment" : `${minutes} min`;
}

/* ------------------------------------------------------------------ */
/* Rendering                                                           */
/* ------------------------------------------------------------------ */

const STATUS_LABEL = {
  pending: "Holding a seat",
  confirmed: "Confirmed",
  waitlisted: "Waitlist",
  cancelled: "Cancelled",
};

function seatBar(seats) {
  const filled = Math.min(seats.taken, seats.capacity);
  const cells = [];
  for (let index = 0; index < seats.capacity; index += 1) {
    const taken = index < filled;
    cells.push(`<span class="seat${taken ? " taken" : ""}"></span>`);
  }
  return cells.join("");
}

function reservationRow(eventId, reservation) {
  const { email, name, status, hold_until: holdUntil, reason } = reservation;
  const badge =
    status === "waitlisted" && reservation.waitlist_position
      ? `#${reservation.waitlist_position} in line`
      : STATUS_LABEL[status] || status;

  const detail =
    status === "pending" && holdUntil
      ? `hold ends ${clock(holdUntil)} (${minutesLeft(holdUntil)} left)`
      : status === "cancelled" && reason === "hold_expired"
        ? "the hold ran out, so the seat went down the line"
        : status === "cancelled"
          ? "seat given up"
          : "";

  const actions = [];
  if (status === "pending") {
    actions.push(`<button data-action="claim" data-email="${escapeHtml(email)}">Claim seat</button>`);
  }
  if (status === "cancelled") {
    actions.push(`<button data-action="reserve" data-email="${escapeHtml(email)}" data-name="${escapeHtml(name)}">Rejoin</button>`);
  } else {
    actions.push(`<button class="ghost" data-action="cancel" data-email="${escapeHtml(email)}">Cancel</button>`);
  }

  return `
    <li class="reservation ${status}">
      <div class="who">
        <span class="name">${escapeHtml(name)}</span>
        <span class="email">${escapeHtml(email)}</span>
      </div>
      <div class="state">
        <span class="pill ${status}">${escapeHtml(badge)}</span>
        ${detail ? `<span class="detail">${escapeHtml(detail)}</span>` : ""}
      </div>
      <div class="actions">${actions.join("")}</div>
    </li>`;
}

function eventCard(view) {
  const { event, seats, reservations } = view;
  const overbooked = seats.overbooked
    ? `<span class="warn">overbooked by ${seats.overbooked}</span>`
    : "";
  const open = state.selected === event.id;

  const rows = reservations.length
    ? reservations.map((reservation) => reservationRow(event.id, reservation)).join("")
    : `<li class="blank">Nobody yet — the first guest takes a seat.</li>`;

  return `
    <article class="panel card" data-event="${escapeHtml(event.id)}">
      <header class="card-head">
        <div>
          <h2>${escapeHtml(event.name)}</h2>
          <p class="meta">
            ${seats.taken}/${seats.capacity} seats taken ·
            ${seats.seats_left} free ·
            ${seats.waitlisted} waiting
            ${overbooked}
            ${event.starts_at ? `· starts ${clock(event.starts_at)}` : ""}
          </p>
        </div>
        <div class="card-tools">
          <button class="ghost" data-action="toggle">${open ? "Hide" : "Open"}</button>
          <button class="ghost danger" data-action="delete">Delete</button>
        </div>
      </header>

      <div class="seatbar" aria-hidden="true">${seatBar(seats)}</div>

      ${
        open
          ? `
      <ul class="reservations">${rows}</ul>

      <form class="row reserve" data-action="reserve-form" autocomplete="off">
        <label>
          <span>Name</span>
          <input name="name" maxlength="80" placeholder="Priya Nair" />
        </label>
        <label>
          <span>E-mail</span>
          <input name="email" type="email" required placeholder="priya@example.in" />
        </label>
        <button type="submit">Reserve a seat</button>
      </form>

      <div class="card-foot">
        <label class="inline">
          <span>Seats</span>
          <input name="capacity" type="number" min="1" max="5000" value="${seats.capacity}" />
        </label>
        <button class="ghost" data-action="capacity">Update seats</button>
        <button class="ghost" data-action="tick">Settle holds now</button>
        <span class="foot-note">Holds last ${event.hold_minutes} min · as of ${clock(view.as_of)}</span>
      </div>`
          : ""
      }
    </article>`;
}

function render() {
  const board = state.board;
  if (!board) return;
  el.events.innerHTML = board.events.map(eventCard).join("");
  el.empty.hidden = board.events.length > 0;
}

/* ------------------------------------------------------------------ */
/* Loading                                                             */
/* ------------------------------------------------------------------ */

async function load({ quiet = false } = {}) {
  try {
    const board = await api("/api/board");
    state.board = board;
    state.skewMs = Date.now() - Date.parse(board.now);
    if (!state.selected && board.events.length) {
      state.selected = board.events[0].event.id;
    }
    if (state.selected && !board.events.some((item) => item.event.id === state.selected)) {
      state.selected = board.events.length ? board.events[0].event.id : null;
    }
    render();
  } catch (error) {
    if (!quiet) say(error.message, "error");
  }
}

async function act(path, body, message) {
  if (state.busy) return;
  state.busy = true;
  try {
    const result = await api(path, { method: "POST", body });
    const changes = result.changes || {};
    const extras = [];
    if (changes.expired?.length) extras.push(`${changes.expired.length} hold(s) ran out`);
    if (changes.promoted?.length) extras.push(`${changes.promoted.join(", ")} moved up`);
    say([message, ...extras].filter(Boolean).join(" · "), "ok");
    await load({ quiet: true });
  } catch (error) {
    say(error.message, "error");
  } finally {
    state.busy = false;
  }
}

/* ------------------------------------------------------------------ */
/* Events                                                              */
/* ------------------------------------------------------------------ */

el.createForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(el.createForm);
  const startsAt = form.get("starts_at");
  const body = {
    name: form.get("name"),
    capacity: Number(form.get("capacity")),
    hold_minutes: Number(form.get("hold_minutes")),
  };
  if (startsAt) body.starts_at = new Date(startsAt).toISOString();
  try {
    const view = await api("/api/events", { method: "POST", body });
    state.selected = view.event.id;
    el.createForm.reset();
    el.createForm.capacity.value = 3;
    el.createForm.hold_minutes.value = 15;
    say(`Created ${view.event.name}`, "ok");
    await load({ quiet: true });
  } catch (error) {
    say(error.message, "error");
  }
});

el.events.addEventListener("click", async (event) => {
  const button = event.target.closest("button[data-action]");
  if (!button) return;
  const card = button.closest("[data-event]");
  const eventId = card.dataset.event;
  const action = button.dataset.action;
  const base = `/api/events/${encodeURIComponent(eventId)}`;

  if (action === "toggle") {
    state.selected = state.selected === eventId ? null : eventId;
    render();
    return;
  }

  if (action === "delete") {
    if (!window.confirm("Delete this event and every reservation on it?")) return;
    try {
      await api(base, { method: "DELETE" });
      say("Event deleted", "ok");
      await load({ quiet: true });
    } catch (error) {
      say(error.message, "error");
    }
    return;
  }

  if (action === "capacity") {
    const input = card.querySelector('input[name="capacity"]');
    try {
      const view = await api(base, {
        method: "PATCH",
        body: { capacity: Number(input.value) },
      });
      say(`${view.seats.capacity} seats on offer`, "ok");
      await load({ quiet: true });
    } catch (error) {
      say(error.message, "error");
    }
    return;
  }

  if (action === "tick") {
    await act(`${base}/tick`, {}, "Holds settled");
    return;
  }

  if (action === "claim") {
    await act(`${base}/claim`, { email: button.dataset.email }, "Seat confirmed");
    return;
  }

  if (action === "cancel") {
    await act(`${base}/cancel`, { email: button.dataset.email }, "Cancelled");
    return;
  }

  if (action === "reserve") {
    await act(
      `${base}/reservations`,
      { email: button.dataset.email, name: button.dataset.name },
      "Back in line",
    );
  }
});

el.events.addEventListener("submit", async (event) => {
  const form = event.target.closest('form[data-action="reserve-form"]');
  if (!form) return;
  event.preventDefault();
  const card = form.closest("[data-event]");
  const data = new FormData(form);
  await act(
    `/api/events/${encodeURIComponent(card.dataset.event)}/reservations`,
    { name: data.get("name"), email: data.get("email") },
    "Reserved",
  );
  form.reset();
});

el.refresh.addEventListener("click", () => load());

el.loadExample.addEventListener("click", async () => {
  try {
    const { event } = await api("/api/example");
    const body = {
      name: event.name,
      capacity: event.capacity,
      hold_minutes: event.hold_minutes,
      starts_at: event.starts_at,
    };
    let view;
    try {
      view = await api("/api/events", { method: "POST", body });
    } catch (error) {
      if (!/already exists/.test(error.message)) throw error;
      say("The example event is already on the board", "info");
      await load({ quiet: true });
      return;
    }
    const id = encodeURIComponent(view.event.id);
    for (const guest of event.guests) {
      await api(`/api/events/${id}/reservations`, {
        method: "POST",
        body: { name: guest.name, email: guest.email },
      });
    }
    state.selected = view.event.id;
    say("Example loaded — claim a seat or let a hold run out", "ok");
    await load({ quiet: true });
  } catch (error) {
    say(error.message, "error");
  }
});

load();
window.setInterval(() => load({ quiet: true }), POLL_MS);
