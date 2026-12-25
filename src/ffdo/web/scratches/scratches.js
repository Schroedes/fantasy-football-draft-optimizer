// The late-scratch alert: your starters who are ruled out before their game,
// and who to start instead. Shared by the home screen and the Lineup tab, which
// both get `scratches` with the data they already load.
const REASON = {
  Out: "is out", IR: "is on injured reserve", PUP: "is on the PUP list",
  Sus: "is suspended", NA: "is away from the team",
  Unprojected: "has no projection today and may not play",
};
const SLOT_DISPLAY = { FLEX: "WRT", SUPER_FLEX: "WRTQ" };

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, c => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

export function loadScratchStyle() {
  if (document.querySelector('link[href$="scratches/scratches.css"]')) return;
  const link = document.createElement("link");
  link.rel = "stylesheet";
  link.href = "/scratches/scratches.css";
  document.head.appendChild(link);
}

function advice(s) {
  const slot = label => escapeHtml(SLOT_DISPLAY[label] || label);
  const r = s.replacement;
  if (!r) return `Nobody on your bench can fill ${slot(s.slot_label)}.`;
  const start = `Start <strong>${escapeHtml(r.name)}</strong>` +
    ` (${escapeHtml(r.team || "no team")}, ${r.points.toFixed(1)} pts projected)`;
  if (!s.moves.length) return `${start} at ${slot(s.slot_label)}.`;
  // The replacement takes the first mover's slot, and each mover the next one.
  return `${start} and move ${s.moves
    .map(m => `${escapeHtml(m.name)} to ${slot(m.to_slot)}`).join(", ")}.`;
}

// One box for all of a lineup's scratches. `league` is {key, name} on the home
// screen, where several leagues can have one and each links to its Lineup tab.
export function renderScratches(scratches, league = null) {
  if (!scratches || !scratches.length) return "";
  const rows = scratches.map(s => `<div class="scratch-row">
      <span class="scratch-who">${escapeHtml(s.name)} ${
        escapeHtml(REASON[s.status] || `is ruled out (${s.status})`)}</span>
      <span class="scratch-advice">${advice(s)}</span>
    </div>`).join("");
  if (!league) return `<div class="scratch" role="alert">${rows}</div>`;
  return `<a class="scratch" role="alert" href="#/league/${encodeURIComponent(league.key)}?tab=lineup">
    <span class="scratch-league">${escapeHtml(league.name)}</span>${rows}</a>`;
}
