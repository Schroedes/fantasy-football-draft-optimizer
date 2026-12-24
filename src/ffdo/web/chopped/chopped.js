// The season screen's Chopped tab: who is in danger of being cut this week,
// fed by GET /api/leagues/{key}/chopped. season.js owns the tab and its state;
// this module only fetches and draws.
const SLEEPER_CHOPPED = 3;   // Sleeper's settings.type

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, c => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

export function isChopped(meta) {
  return meta?.provider === "sleeper" && meta?.raw_settings?.type === SLEEPER_CHOPPED;
}

export async function loadChopped(leagueKey) {
  if (!document.querySelector('link[href$="chopped/chopped.css"]')) {
    const link = document.createElement("link");
    link.rel = "stylesheet";
    link.href = "/chopped/chopped.css";
    document.head.appendChild(link);
  }
  try {
    const res = await fetch(`/api/leagues/${encodeURIComponent(leagueKey)}/chopped`);
    const body = await res.json().catch(() => ({}));
    return res.ok ? body : { error: body.detail || "Couldn't load the Chopped view" };
  } catch {
    return { error: "Couldn't load the Chopped view" };
  }
}

const money = n => `$${Math.round(n).toLocaleString("en-US")}`;

// A real but tiny chance must not read as "safe".
const percent = t => t.risk > 0 && t.risk_pct === 0 ? "&lt;1%" : `${t.risk_pct}%`;

export function renderChopped(d) {
  if (d.error) return `<div class="lineup-error">${escapeHtml(d.error)}</div>`;
  return headline(d) + hoardingWarning(d.hoarding) + table(d) + cutTeams(d) + legend(d);
}

function headline(d) {
  const week = `Week ${d.nfl_week.week}`;
  if (d.status === "not_started") {
    return `<div class="chop-head"><p class="chop-sub">The first cut is after week 1. Risks appear once the season starts.</p></div>`;
  }
  if (d.status === "finished") {
    const winner = d.teams.length === 1 ? d.teams[0] : null;
    const text = !winner ? "The season is over."
      : winner.is_you ? "You won. You're the last team standing."
      : `${escapeHtml(winner.team_name)} won.`;
    return `<div class="chop-head"><p class="chop-title">${text}</p></div>`;
  }
  if (d.you !== "in") {
    const text = d.you === "cut" ? "You've been cut" : `${week}: who's in danger`;
    return `<div class="chop-head"><p class="chop-title">${text}</p>
      <p class="chop-sub">${d.teams.length} teams are left. One is cut after ${week.toLowerCase()}.</p></div>`;
  }
  const rank = d.teams.findIndex(t => t.is_you) + 1;
  const you = d.teams[rank - 1];
  const place = rank === 1 ? "The highest risk" : `Number ${rank} in risk`;
  return `<div class="chop-head">
    <p class="chop-title"><span class="chop-big">${percent(you)}</span> chance you're cut in ${week.toLowerCase()}</p>
    <p class="chop-sub">${place} of the ${d.teams.length} teams left. An even share would be ${Math.round(100 / d.teams.length)}%.</p>
  </div>`;
}

function hoardingWarning(h) {
  if (!h) return "";
  const others = h.spent_more === h.others
    ? `All ${h.others} other teams left have spent more.`
    : `${h.spent_more} of the other ${h.others} teams left have spent more.`;
  return `<div class="chop-warning" role="note">
    <strong>You may be hoarding FAAB.</strong>
    You've spent ${money(h.spent)} of ${money(h.budget)}. ${others}
    <span class="chop-evidence">In 169 past Chopped seasons, the teams that had spent least by week 4 won 18% of the time, the others about 23%. That may not be cause and effect.</span>
  </div>`;
}

function table(d) {
  if (!d.teams.length || d.status === "not_started") return "";
  const live = d.status === "live";
  const faab = d.teams.some(t => t.faab_left != null);
  if (!live && !faab) return "";
  // Bars are scaled to the riskiest team: in a full league every risk is small.
  const most = Math.max(...d.teams.map(t => t.risk || 0), 0.01);
  const rows = d.teams.map(t => `<tr class="${t.is_you ? "you" : ""}">
      <th scope="row"><span class="chop-team">${escapeHtml(t.team_name)}</span>${t.is_you ? `<span class="you-badge">YOU</span>` : ""}</th>
      ${live ? `<td class="chop-risk"><span class="chop-bar" aria-hidden="true"><span style="width:${(100 * t.risk / most).toFixed(1)}%"></span></span><span class="chop-pct">${percent(t)}</span></td>
      <td class="chop-num">${t.projected.toFixed(1)}</td>` : ""}
      ${faab ? `<td class="chop-num">${money(t.faab_left)}</td>` : ""}
    </tr>`).join("");
  return `<table class="chop-table">
    <thead><tr><th scope="col">Team</th>${live ? `<th scope="col">Cut risk</th><th scope="col" class="chop-num">Projected</th>` : ""}${faab ? `<th scope="col" class="chop-num">FAAB left</th>` : ""}</tr></thead>
    <tbody>${rows}</tbody></table>`;
}

function cutTeams(d) {
  if (!d.cut_teams.length) return "";
  return `<p class="chop-cut"><span class="section-label">Already cut</span> ${d.cut_teams.map(escapeHtml).join(", ")}</p>`;
}

function legend(d) {
  if (d.status !== "live") return "";
  return `<p class="legend">Projected is each team's best available lineup, with real points once a player's game is over. Projections flag danger only roughly, and the most endangered teams have been cut a little more often than this kind of estimate says.</p>`;
}
