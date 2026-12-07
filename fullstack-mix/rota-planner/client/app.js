// Rota Planner client: vanilla JS, no build step. Talks to the same origin.

const WEEKDAYS = [
  { key: "mon", label: "Mon" },
  { key: "tue", label: "Tue" },
  { key: "wed", label: "Wed" },
  { key: "thu", label: "Thu" },
  { key: "fri", label: "Fri" },
  { key: "sat", label: "Sat" },
  { key: "sun", label: "Sun" },
];

const state = { people: [], roster: null };

const $ = (id) => document.getElementById(id);

/** Small DOM helper: el("div", {class: "x"}, child, ...). */
function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key === "dataset") Object.assign(node.dataset, value);
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : String(value));
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

// -- dates ----------------------------------------------------------------

function isoDate(date) {
  const local = new Date(date.getTime() - date.getTimezoneOffset() * 60000);
  return local.toISOString().slice(0, 10);
}

function addDays(date, days) {
  const copy = new Date(date.getTime());
  copy.setDate(copy.getDate() + days);
  return copy;
}

function shortDay(iso) {
  const date = new Date(`${iso}T00:00:00`);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleDateString(undefined, { day: "2-digit", month: "short" });
}

function longDay(iso) {
  const date = new Date(`${iso}T00:00:00`);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleDateString(undefined, { weekday: "short", day: "2-digit", month: "short" });
}

// -- API ------------------------------------------------------------------

async function api(path, options = {}) {
  const init = { ...options };
  if (init.body) init.headers = { "Content-Type": "application/json", ...(init.headers || {}) };
  const response = await fetch(path, init);
  const text = await response.text();
  let payload = null;
  if (text) {
    try {
      payload = JSON.parse(text);
    } catch {
      payload = null;
    }
  }
  if (!response.ok) {
    throw new Error((payload && payload.error) || `Request failed (${response.status})`);
  }
  return payload;
}

function showError(message) {
  const banner = $("error");
  banner.textContent = message;
  banner.hidden = false;
}

function clearError() {
  const banner = $("error");
  banner.textContent = "";
  banner.hidden = true;
}

// -- team -----------------------------------------------------------------

function renderTeam() {
  const list = $("team-list");
  list.replaceChildren();
  $("team-empty").hidden = state.people.length > 0;
  $("team-count").textContent =
    state.people.length === 1 ? "1 person" : `${state.people.length} people`;

  for (const person of state.people) {
    const cap = person.max_shifts === null ? "no cap" : `cap ${person.max_shifts}`;
    const chips = el("div", { class: "chips" });

    if (person.unavailable.length === 0) {
      chips.append(el("span", { class: "chip muted", text: "available every day" }));
    }
    for (const day of person.unavailable) {
      chips.append(
        el("button", {
          class: "chip",
          type: "button",
          title: `Remove ${day}`,
          text: `${shortDay(day)} ×`,
          onclick: () => removeDay(person.id, day),
        }),
      );
    }

    const dayInput = el("input", {
      type: "date",
      "aria-label": `Day away for ${person.name}`,
    });
    const awayForm = el(
      "form",
      {
        class: "away-form",
        onsubmit: (event) => {
          event.preventDefault();
          if (!dayInput.value) return;
          addDay(person.id, dayInput.value).then(() => {
            dayInput.value = "";
          });
        },
      },
      dayInput,
      el("button", { type: "submit", text: "Away" }),
    );

    list.append(
      el(
        "li",
        { class: "person" },
        el(
          "div",
          { class: "person-head" },
          el("span", { class: "person-name", text: person.name }),
          el(
            "span",
            { class: "person-meta" },
            el("span", { class: "cap", text: cap }),
            el("button", {
              class: "icon-button",
              type: "button",
              title: `Remove ${person.name}`,
              text: "×",
              onclick: () => removePerson(person),
            }),
          ),
        ),
        chips,
        awayForm,
      ),
    );
  }
}

async function refreshPeople() {
  const payload = await api("/api/people");
  state.people = payload.people;
  renderTeam();
}

async function addPerson(event) {
  event.preventDefault();
  clearError();
  const name = $("person-name").value.trim();
  const capText = $("person-cap").value.trim();
  if (!name) return;

  const body = { name };
  if (capText !== "") body.max_shifts = Number(capText);

  try {
    await api("/api/people", { method: "POST", body: JSON.stringify(body) });
    $("person-name").value = "";
    $("person-cap").value = "";
    await refreshPeople();
    await regenerateIfShowing();
  } catch (error) {
    showError(error.message);
  }
}

async function removePerson(person) {
  if (!window.confirm(`Remove ${person.name} from the team?`)) return;
  clearError();
  try {
    await api(`/api/people/${encodeURIComponent(person.id)}`, { method: "DELETE" });
    await refreshPeople();
    await regenerateIfShowing();
  } catch (error) {
    showError(error.message);
  }
}

async function addDay(personId, day) {
  clearError();
  try {
    await api(`/api/people/${encodeURIComponent(personId)}/unavailable`, {
      method: "POST",
      body: JSON.stringify({ day }),
    });
    await refreshPeople();
    await regenerateIfShowing();
  } catch (error) {
    showError(error.message);
  }
}

async function removeDay(personId, day) {
  clearError();
  try {
    await api(
      `/api/people/${encodeURIComponent(personId)}/unavailable/${encodeURIComponent(day)}`,
      { method: "DELETE" },
    );
    await refreshPeople();
    await regenerateIfShowing();
  } catch (error) {
    showError(error.message);
  }
}

// -- roster ---------------------------------------------------------------

function selectedWeekdays() {
  return [...document.querySelectorAll('input[name="weekday"]:checked')].map(
    (input) => input.value,
  );
}

function renderWeekdays() {
  const box = $("weekday-boxes");
  box.replaceChildren();
  for (const day of WEEKDAYS) {
    const input = el("input", {
      type: "checkbox",
      name: "weekday",
      value: day.key,
      checked: day.key !== "sat" && day.key !== "sun",
    });
    box.append(el("label", {}, input, day.label));
  }
}

function renderSummary(report) {
  const summary = $("summary");
  summary.replaceChildren(
    el(
      "dl",
      { class: "stat" },
      el("dt", { text: "Slots filled" }),
      el("dd", {}, `${report.filled}`, el("small", { text: ` / ${report.total_slots}` })),
    ),
    el(
      "dl",
      { class: "stat" },
      el("dt", { text: "Spread" }),
      el("dd", {}, `${report.spread}`, el("small", { text: " shift(s)" })),
    ),
    el(
      "dl",
      { class: "stat" },
      el("dt", { text: "Unfilled" }),
      el("dd", { text: String(report.unfilled) }),
    ),
    el(
      "dl",
      { class: "stat" },
      el("dt", { text: "People" }),
      el("dd", { text: String(report.people) }),
    ),
  );
  summary.hidden = false;
}

function renderFairness(report) {
  const box = $("fairness");
  box.replaceChildren();
  const peak = Math.max(1, ...report.per_person.map((entry) => entry.shifts));

  for (const entry of report.per_person) {
    const fill = el("div", { class: "bar-fill" });
    fill.style.width = `${Math.round((entry.shifts / peak) * 100)}%`;
    const cap = entry.max_shifts === null ? "" : ` · cap ${entry.max_shifts}`;
    box.append(
      el(
        "div",
        { class: "bar-row", title: `${entry.name}: ${entry.shifts} shift(s)${cap}` },
        el("span", { class: "bar-name", text: entry.name }),
        el("div", { class: "bar-track" }, fill),
        el("span", { class: "bar-value", text: `${entry.shifts} · ${entry.share}%` }),
      ),
    );
  }
}

function renderDays(roster) {
  const box = $("days");
  box.replaceChildren();

  for (const day of roster.days) {
    const slots = el("div", { class: "slots" });
    for (const slot of day.slots) {
      if (slot.person_id === null) {
        slots.append(
          el("span", {
            class: "slot unfilled",
            title: slot.reason || "unfilled",
            text: "unfilled",
          }),
        );
      } else {
        slots.append(el("span", { class: "slot", text: slot.person }));
      }
    }
    box.append(
      el(
        "div",
        { class: "day" },
        el(
          "div",
          { class: "day-label" },
          el("span", { text: longDay(day.day) }),
          el("span", { class: "weekday", text: day.weekday }),
        ),
        slots,
      ),
    );
  }
}

function renderWarnings(roster) {
  const box = $("warnings");
  box.replaceChildren();
  for (const warning of roster.report.warnings) {
    box.append(el("li", { text: warning }));
  }
}

function renderRoster() {
  const roster = state.roster;
  $("roster-empty").hidden = Boolean(roster);
  if (!roster) {
    $("summary").hidden = true;
    $("fairness").replaceChildren();
    $("days").replaceChildren();
    $("warnings").replaceChildren();
    return;
  }
  renderSummary(roster.report);
  renderFairness(roster.report);
  renderDays(roster);
  renderWarnings(roster);
}

async function generate(event) {
  if (event) event.preventDefault();
  clearError();

  const weekdays = selectedWeekdays();
  if (weekdays.length === 0) {
    showError("Pick at least one day of the week.");
    return;
  }

  const body = {
    start: $("roster-start").value,
    end: $("roster-end").value,
    slots_per_day: Number($("roster-slots").value || 1),
    weekdays,
  };

  try {
    state.roster = await api("/api/roster", {
      method: "POST",
      body: JSON.stringify(body),
    });
    renderRoster();
  } catch (error) {
    showError(error.message);
  }
}

async function regenerateIfShowing() {
  if (!state.roster) return;
  await generate();
}

// -- boot -----------------------------------------------------------------

async function init() {
  renderWeekdays();
  const today = new Date();
  $("roster-start").value = isoDate(today);
  $("roster-end").value = isoDate(addDays(today, 6));

  $("person-form").addEventListener("submit", addPerson);
  $("roster-form").addEventListener("submit", generate);

  try {
    await refreshPeople();
  } catch (error) {
    showError(`Could not load the team: ${error.message}`);
  }
}

document.addEventListener("DOMContentLoaded", init);
