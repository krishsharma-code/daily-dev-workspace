/* Leave Ledger — vanilla JS, no build step.
 *
 * The server owns every rule (which lot pays for a request, what carries, what
 * lapses); this file renders /api/board and posts the actions. Nothing here
 * computes a balance: if the screen and the ledger ever disagree, the ledger
 * wins.
 */

const state = {
  board: null,
  selected: null, // employee code
  busy: false,
};

const el = {
  team: document.getElementById("team"),
  empty: document.getElementById("empty"),
  status: document.getElementById("status"),
  detail: document.getElementById("detail"),
  detailBody: document.getElementById("detail-body"),
  requests: document.getElementById("requests"),
  asOf: document.getElementById("as-of"),
  refresh: document.getElementById("refresh"),
  loadExample: document.getElementById("load-example"),
  accrue: document.getElementById("accrue"),
  rollover: document.getElementById("rollover"),
  requestForm: document.getElementById("request-form"),
  requestEmployee: document.getElementById("request-employee"),
  employeeForm: document.getElementById("employee-form"),
  stats: {
    people: document.getElementById("stat-people"),
    available: document.getElementById("stat-available"),
    pending: document.getElementById("stat-pending"),
    approved: document.getElementById("stat-approved"),
    lapsed: document.getElementById("stat-lapsed"),
  },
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
  window.clearTimeout(say.timer);
  if (!message) return;
  say.timer = window.setTimeout(() => {
    el.status.textContent = "";
  }, 7000);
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

function days(value) {
  const number = Number(value || 0);
  return Number.isInteger(number) ? String(number) : number.toFixed(2);
}

function prettyDate(iso) {
  if (!iso) return "—";
  const [year, month, day] = iso.split("-").map(Number);
  return new Date(Date.UTC(year, month - 1, day)).toLocaleDateString([], {
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  });
}

function asOfParam() {
  return el.asOf.value ? `?as_of=${encodeURIComponent(el.asOf.value)}` : "";
}

async function run(work, success) {
  if (state.busy) return;
  state.busy = true;
  try {
    const result = await work();
    if (success) say(success(result));
    await load();
  } catch (error) {
    say(error.message, "error");
  } finally {
    state.busy = false;
  }
}

/* ------------------------------------------------------------------ */
/* Loading and rendering                                               */
/* ------------------------------------------------------------------ */

async function load() {
  const board = await api(`/api/board${asOfParam()}`);
  state.board = board;
  if (!el.asOf.value) el.asOf.value = board.as_of;

  const people = board.employees;
  if (state.selected && !people.some((p) => p.employee.code === state.selected)) {
    state.selected = null;
  }
  if (!state.selected && people.length) state.selected = people[0].employee.code;

  renderStats(board);
  renderTeam(board);
  renderDetail();
  renderRequests(board);
  fillEmployeeSelect(people);
}

function renderStats(board) {
  const counts = board.counts;
  el.stats.people.textContent = counts.employees;
  el.stats.available.textContent = days(counts.available);
  el.stats.pending.textContent = days(counts.pending);
  el.stats.approved.textContent = days(counts.approved);
  el.stats.lapsed.textContent = days(counts.lapsed);
}

function renderTeam(board) {
  el.empty.hidden = board.employees.length > 0;
  el.team.innerHTML = board.employees
    .map((person) => {
      const who = person.employee;
      const active = who.code === state.selected ? " is-active" : "";
      const negative = person.free < 0 ? " is-negative" : "";
      const next = person.next_expiry
        ? `${days(person.next_expiry.days)} day(s) expire ${prettyDate(person.next_expiry.on)}`
        : "Nothing expiring";
      return `
        <button type="button" class="card${active}" data-code="${escapeHtml(who.code)}">
          <span class="card-top">
            <span class="card-name">${escapeHtml(who.name)}</span>
            <span class="card-code">${escapeHtml(who.code)}</span>
          </span>
          <span class="card-balance${negative}">
            <strong>${days(person.free)}</strong>
            <span>free</span>
          </span>
          <span class="card-meta">
            ${days(person.available)} available · ${days(person.pending)} pending ·
            ${days(person.approved)} approved${person.overdraft ? ` · ${days(person.overdraft)} over` : ""}
          </span>
          <span class="card-next">${escapeHtml(next)}</span>
        </button>`;
    })
    .join("");
}

function renderDetail() {
  const person = state.board?.employees.find((p) => p.employee.code === state.selected);
  if (!person) {
    el.detail.hidden = true;
    return;
  }
  el.detail.hidden = false;
  const who = person.employee;

  const lots = person.lots.length
    ? person.lots
        .slice()
        .reverse()
        .map((lot) => {
          const status = lot.expired ? "expired" : lot.live ? "live" : "not yet";
          return `
            <tr class="lot-${status.replace(" ", "-")}">
              <td>${escapeHtml(prettyDate(lot.credited_on))}</td>
              <td>${escapeHtml(prettyDate(lot.expires_on))}</td>
              <td>${escapeHtml(lot.source)}</td>
              <td class="num">${days(lot.days)}</td>
              <td class="num">${days(lot.remaining)}</td>
              <td><span class="pill pill-${status.replace(" ", "-")}">${escapeHtml(status)}</span></td>
            </tr>`;
        })
        .join("")
    : `<tr><td colspan="6" class="muted">No lots yet — press “Accrue to date”.</td></tr>`;

  const lapses = person.lapses.length
    ? person.lapses
        .map(
          (lapse) =>
            `<li>${days(lapse.days)} day(s) lapsed ${escapeHtml(prettyDate(lapse.lapsed_on))} — ${escapeHtml(lapse.reason)}</li>`,
        )
        .join("")
    : `<li class="muted">Nothing has lapsed.</li>`;

  const rollovers = person.rollovers.length
    ? person.rollovers
        .map(
          (row) =>
            `<li>${row.year}: ${days(row.leftover)} left, ${days(row.carried)} carried, ${days(row.lapsed)} lapsed</li>`,
        )
        .join("")
    : `<li class="muted">No year has been rolled over yet.</li>`;

  el.detailBody.innerHTML = `
    <div class="detail-head">
      <div>
        <h3>${escapeHtml(who.name)}</h3>
        <p class="muted">
          Joined ${escapeHtml(prettyDate(who.joined_on))} ·
          ${days(who.monthly_accrual)} day(s) a month ·
          carries up to ${days(who.carry_cap)} for ${who.carry_months} month(s) ·
          ${who.max_negative > 0 ? `may go ${days(who.max_negative)} negative` : "never negative"}
        </p>
      </div>
      <dl class="figures">
        <div><dt>Available</dt><dd>${days(person.available)}</dd></div>
        <div><dt>Pending</dt><dd>${days(person.pending)}</dd></div>
        <div><dt>Approved</dt><dd>${days(person.approved)}</dd></div>
        <div><dt>Lapsed</dt><dd>${days(person.lapsed)}</dd></div>
        <div><dt>Free</dt><dd class="${person.free < 0 ? "negative" : ""}">${days(person.free)}</dd></div>
      </dl>
    </div>

    <h4>Lots</h4>
    <table class="lots">
      <thead>
        <tr>
          <th>Credited</th><th>Expires</th><th>Source</th>
          <th class="num">Days</th><th class="num">Left</th><th>State</th>
        </tr>
      </thead>
      <tbody>${lots}</tbody>
    </table>

    <div class="notes">
      <div>
        <h4>Lapses</h4>
        <ul>${lapses}</ul>
      </div>
      <div>
        <h4>Year ends</h4>
        <ul>${rollovers}</ul>
      </div>
    </div>`;
}

function renderRequests(board) {
  const rows = [];
  board.employees.forEach((person) => {
    person.requests.forEach((request) => rows.push({ person, request }));
  });
  rows.sort((a, b) => (a.request.start_on < b.request.start_on ? 1 : -1));

  if (!rows.length) {
    el.requests.innerHTML = `<p class="muted">Nothing booked yet.</p>`;
    return;
  }

  el.requests.innerHTML = rows
    .map(({ person, request }) => {
      const pending = request.status === "pending";
      const cancellable = request.status === "pending" || request.status === "approved";
      const range =
        request.start_on === request.end_on
          ? prettyDate(request.start_on)
          : `${prettyDate(request.start_on)} – ${prettyDate(request.end_on)}`;
      return `
        <article class="request" data-id="${request.id}">
          <div class="request-main">
            <span class="request-who">${escapeHtml(person.employee.name)}</span>
            <span class="request-when">${escapeHtml(range)}${request.portion === "half" ? " (half day)" : ""}</span>
            <span class="request-days">${days(request.days)} day(s)</span>
            <span class="pill pill-${escapeHtml(request.status)}">${escapeHtml(request.status)}</span>
            ${request.uncovered ? `<span class="pill pill-warn">${days(request.uncovered)} uncovered</span>` : ""}
          </div>
          ${request.reason ? `<p class="request-reason">${escapeHtml(request.reason)}</p>` : ""}
          <div class="request-actions">
            ${pending ? `<button type="button" data-act="approve" data-id="${request.id}">Approve</button>` : ""}
            ${pending ? `<button type="button" class="ghost" data-act="reject" data-id="${request.id}">Reject</button>` : ""}
            ${cancellable ? `<button type="button" class="ghost" data-act="cancel" data-id="${request.id}">Cancel</button>` : ""}
          </div>
        </article>`;
    })
    .join("");
}

function fillEmployeeSelect(people) {
  const current = el.requestEmployee.value || state.selected || "";
  el.requestEmployee.innerHTML = people
    .map(
      (person) =>
        `<option value="${escapeHtml(person.employee.code)}">${escapeHtml(person.employee.name)} — ${days(person.free)} free</option>`,
    )
    .join("");
  if (people.some((person) => person.employee.code === current)) {
    el.requestEmployee.value = current;
  } else if (state.selected) {
    el.requestEmployee.value = state.selected;
  }
}

/* ------------------------------------------------------------------ */
/* Actions                                                             */
/* ------------------------------------------------------------------ */

el.team.addEventListener("click", (event) => {
  const card = event.target.closest(".card");
  if (!card) return;
  state.selected = card.dataset.code;
  renderTeam(state.board);
  renderDetail();
});

el.requests.addEventListener("click", (event) => {
  const button = event.target.closest("button[data-act]");
  if (!button) return;
  const { act, id } = button.dataset;
  const path = `/api/requests/${id}/${act}`;
  run(
    () => api(path, { method: "POST", body: { as_of: el.asOf.value || undefined } }),
    (result) => `Request #${id} is now ${result.request.status}.`,
  );
});

el.refresh.addEventListener("click", () => run(async () => {}, () => "Refreshed."));

el.asOf.addEventListener("change", () => run(async () => {}));

el.loadExample.addEventListener("click", () =>
  run(
    () => api("/api/example", { method: "POST", body: { as_of: el.asOf.value || undefined } }),
    (result) =>
      result.added.length
        ? `Loaded the example team (${result.added.length} new).`
        : "The example team was already loaded; nothing was credited twice.",
  ),
);

el.accrue.addEventListener("click", () => {
  if (!state.selected) return;
  run(
    () =>
      api(`/api/employees/${encodeURIComponent(state.selected)}/accrue`, {
        method: "POST",
        body: { as_of: el.asOf.value || undefined },
      }),
    (result) =>
      result.created
        ? `Credited ${days(result.days)} day(s) across ${result.created} month(s).`
        : "Already accrued up to that date.",
  );
});

el.rollover.addEventListener("click", () => {
  if (!state.selected) return;
  const year = Number((el.asOf.value || state.board.as_of).slice(0, 4));
  run(
    () =>
      api(`/api/employees/${encodeURIComponent(state.selected)}/rollover`, {
        method: "POST",
        body: { year, as_of: el.asOf.value || undefined },
      }),
    (result) =>
      result.already
        ? `${result.year} was already rolled over: ${days(result.carried)} carried.`
        : `${result.year}: ${days(result.carried)} carried to ${prettyDate(result.expires_on)}, ${days(result.lapsed)} lapsed.`,
  );
});

el.requestForm.addEventListener("submit", (event) => {
  event.preventDefault();
  const form = new FormData(el.requestForm);
  const body = {
    employee: form.get("employee"),
    start_on: form.get("start_on"),
    end_on: form.get("end_on") || undefined,
    portion: form.get("portion"),
    reason: form.get("reason") || undefined,
    as_of: el.asOf.value || undefined,
  };
  run(
    () => api("/api/requests", { method: "POST", body }),
    (result) => `Booked ${days(result.request.days)} day(s) as pending.`,
  ).then(() => el.requestForm.reset());
});

el.employeeForm.addEventListener("submit", (event) => {
  event.preventDefault();
  const form = new FormData(el.employeeForm);
  const body = {
    code: form.get("code"),
    name: form.get("name"),
    joined_on: form.get("joined_on"),
    monthly_accrual: Number(form.get("monthly_accrual")),
    carry_cap: Number(form.get("carry_cap")),
    carry_months: Number(form.get("carry_months")),
    max_negative: Number(form.get("max_negative")),
  };
  run(
    () => api("/api/employees", { method: "POST", body }),
    (result) => `Added ${result.name} (${result.code}).`,
  ).then(() => el.employeeForm.reset());
});

/* ------------------------------------------------------------------ */

load().catch((error) => say(error.message, "error"));
