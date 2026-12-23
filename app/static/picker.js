// Team picker on /my-team. Data comes from the JSON block in the page.
(() => {
  const data = JSON.parse(document.getElementById("picker-data").textContent);
  const form = document.getElementById("picker");
  const csrf = form.dataset.csrf;
  const byId = new Map(data.players.map(p => [p.id, p]));
  const picked = new Set(Object.keys(data.selected).map(Number).filter(id => byId.has(id)));
  let captain = Number(Object.keys(data.selected).find(k => data.selected[k])) || null;
  const PAGE = 40;
  let shown = PAGE;

  const $ = id => document.getElementById(id);
  const rows = $("player-rows"), message = $("message"), nameInput = $("team-name");
  const filter = $("filter"), clubSelect = $("club"), kindSelect = $("kind"), sortSelect = $("sort"), affordable = $("affordable");
  nameInput.value = data.teamName;

  for (const club of [...new Set(data.players.map(p => p.club).filter(Boolean))].sort()) {
    clubSelect.append(new Option(club, club));
  }

  const el = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  };
  const show = (text, kind) => { message.textContent = text || ""; message.className = `flash ${kind || ""}`; };
  const spent = () => [...picked].reduce((sum, id) => sum + byId.get(id).cost, 0);
  const sideOf = p => [p.club, p.side].filter(Boolean).join(" · ");
  const clubCount = club => [...picked].filter(id => byId.get(id).club === club).length;
  const clubFull = p => Boolean(p.club) && clubCount(p.club) >= data.maxPerClub;
  const ROLES = { batter: ["BAT", "Batter"], bowler: ["BOWL", "Bowler"], allrounder: ["AR", "All-rounder"] };
  const tagsOf = p => {
    const tags = [];
    if (ROLES[p.role]) {
      const r = el("span", "tag tag-role", ROLES[p.role][0]);
      r.title = ROLES[p.role][1];
      tags.push(r);
    }
    if (p.womens) tags.push(el("span", "tag tag-w", "W"));
    if (p.junior) tags.push(el("span", "tag tag-j", "J"));
    for (const t of tags) if (!t.title) t.title = t.textContent === "W" ? "Plays women's cricket" : "Plays junior cricket";
    return tags;
  };

  function ruleStatus() {
    const players = [...picked].map(id => byId.get(id));
    const w = players.filter(p => p.womens).length;
    const j = players.filter(p => p.junior).length;
    const either = players.filter(p => p.womens || p.junior).length;
    const counts = {};
    for (const p of players) if (p.club) counts[p.club] = (counts[p.club] || 0) + 1;
    const [topClub, top] = Object.entries(counts).sort((a, b) => b[1] - a[1])[0] || ["", 0];
    const rules = [
      { ok: w >= data.minWomens, text: `At least ${data.minWomens} women's player${data.minWomens === 1 ? "" : "s"} (${w})` },
      { ok: j >= data.minJuniors, text: `At least ${data.minJuniors} junior player${data.minJuniors === 1 ? "" : "s"} (${j})` },
      { ok: top <= data.maxPerClub,
        text: top ? `At most ${data.maxPerClub} per club (${topClub}: ${top})` : `At most ${data.maxPerClub} per club` },
    ];
    if (w >= data.minWomens && j >= data.minJuniors && either < data.minWomens + data.minJuniors) {
      rules.push({ ok: false, text: "One player can't count as both women's and junior" });
    }
    return rules;
  }

  function renderSheet() {
    const squad = $("squad");
    squad.replaceChildren();
    const ids = [...picked].sort((a, b) => byId.get(b).cost - byId.get(a).cost);
    ids.forEach((id, i) => {
      const p = byId.get(id);
      const li = el("li", "slot" + (id === captain ? " is-captain" : ""));
      const who = el("span", "who");
      const nm = el("b");
      nm.append(el("span", "nm", p.name), ...tagsOf(p));
      who.append(nm, el("small", "", sideOf(p)));
      const cap = el("button", "icon-btn cap-btn", "C");
      cap.type = "button";
      cap.setAttribute("aria-pressed", String(id === captain));
      cap.setAttribute("aria-label", `Make ${p.name} captain`);
      cap.addEventListener("click", () => { captain = id; render(); save(); });
      const remove = el("button", "icon-btn remove-btn", "×");
      remove.type = "button";
      remove.setAttribute("aria-label", `Remove ${p.name}`);
      remove.addEventListener("click", () => toggle(id));
      li.append(el("span", "no", i + 1), who, el("span", "price", p.cost.toFixed(1)), cap, remove);
      squad.append(li);
    });
    for (let i = ids.length; i < data.teamSize; i++) {
      const li = el("li", "slot empty");
      li.append(el("span", "no", i + 1), el("span", "who", "Add a player"));
      squad.append(li);
    }
    const total = spent();
    const left = data.budget - total;
    $("count").textContent = picked.size;
    $("left").textContent = left.toFixed(1);
    const meter = $("meter");
    meter.classList.toggle("over", left < -1e-9);
    meter.firstElementChild.style.width = `${Math.min(100, (total / data.budget) * 100)}%`;
    const checks = $("rules-check");
    checks.replaceChildren();
    for (const r of ruleStatus()) {
      const li = el("li", r.ok ? "ok" : "todo", r.text);
      li.prepend(el("span", "mark", r.ok ? "✓" : "•"));
      checks.append(li);
    }
  }

  function visiblePlayers() {
    const q = filter.value.trim().toLowerCase();
    const club = clubSelect.value;
    const kind = kindSelect.value;
    const left = data.budget - spent();
    const list = data.players.filter(p =>
      (!club || p.club === club) &&
      (!kind || (kind.startsWith("role:") ? p.role === kind.slice(5) : p[kind])) &&
      (!q || `${p.name} ${p.team ?? ""}`.toLowerCase().includes(q)) &&
      (!affordable.checked || picked.has(p.id) || p.cost <= left + 1e-9));
    const sorts = {
      "points": (a, b) => b.total_points - a.total_points || a.name.localeCompare(b.name),
      "cost-desc": (a, b) => b.cost - a.cost || b.total_points - a.total_points,
      "cost-asc": (a, b) => a.cost - b.cost || b.total_points - a.total_points,
      "name": (a, b) => a.name.localeCompare(b.name),
    };
    return list.sort(sorts[sortSelect.value]);
  }

  function renderList() {
    const list = visiblePlayers();
    rows.replaceChildren();
    if (!list.length) rows.append(el("li", "empty", "No players match."));
    for (const p of list.slice(0, shown)) {
      const isPicked = picked.has(p.id);
      const li = el("li", "player-row" + (isPicked ? " picked" : ""));
      const who = el("span", "who");
      const name = el("a", "player-link", p.name);
      name.href = `/players/${encodeURIComponent(p.id)}`;
      name.target = "_blank";
      name.rel = "noopener";
      name.title = "Points breakdown (opens in a new tab)";
      const nameLine = el("b");
      nameLine.append(name, ...tagsOf(p));
      who.append(nameLine, el("small", "", sideOf(p)));
      const pts = el("span", "pts", p.total_points);
      pts.append(el("small", "", "pts"));
      const full = !isPicked && (picked.size >= data.teamSize || clubFull(p));
      const add = el("button", "button small add-btn" + (isPicked ? " added" : full ? " full" : ""), isPicked ? "Remove" : "Add");
      if (full) add.title = picked.size >= data.teamSize ? "Your XI is full. Remove a player first."
                                                         : `You already have ${data.maxPerClub} players from ${p.club}.`;
      add.type = "button";
      add.setAttribute("aria-label", `${isPicked ? "Remove" : "Add"} ${p.name}`);
      add.addEventListener("click", () => toggle(p.id));
      li.append(who, pts, el("span", "pill cost", p.cost.toFixed(1)), add);
      rows.append(li);
    }
    $("more-wrap").hidden = list.length <= shown;
  }

  function render() { renderSheet(); renderList(); }

  // A random XI that meets every rule: two (or more) women's and junior
  // players who aren't the same people, the club limit and the budget.
  // Players who've scored this season are preferred, so it isn't full of
  // people who no longer play.
  function randomTeam() {
    const shuffle = list => {
      const a = [...list];
      for (let i = a.length - 1; i > 0; i--) {
        const k = Math.floor(Math.random() * (i + 1));
        [a[i], a[k]] = [a[k], a[i]];
      }
      return a;
    };
    const active = data.players.filter(p => p.total_points !== 0);
    const pool = active.length >= data.teamSize * 3 ? active : data.players;
    const cheapest = Math.min(...pool.map(p => p.cost));
    for (let attempt = 0; attempt < 500; attempt++) {
      const team = [], clubs = {};
      let spent = 0;
      const fits = p => {
        if (team.includes(p) || (p.club && (clubs[p.club] || 0) >= data.maxPerClub)) return false;
        const slotsAfter = data.teamSize - team.length - 1;
        return spent + p.cost + slotsAfter * cheapest <= data.budget + 1e-9;
      };
      const add = p => { team.push(p); spent += p.cost; if (p.club) clubs[p.club] = (clubs[p.club] || 0) + 1; };
      const take = (list, n) => { for (const p of shuffle(list)) { if (n <= 0) break; if (fits(p)) { add(p); n--; } } return n <= 0; };
      if (!take(pool.filter(p => p.womens), data.minWomens)) continue;
      if (!take(pool.filter(p => p.junior), data.minJuniors)) continue;
      if (!take(pool, data.teamSize - team.length)) continue;
      return team;
    }
    return null;
  }

  $("random").addEventListener("click", () => {
    if (picked.size && !window.confirm("Replace the players you've picked with a random team?")) return;
    const team = randomTeam();
    if (!team) {
      show("Couldn't find a random team that fits the rules. Try again.", "error");
      return;
    }
    picked.clear();
    for (const p of team) picked.add(p.id);
    captain = team[Math.floor(Math.random() * team.length)].id;
    shown = PAGE;
    render();
    show(`Random team picked, captain ${byId.get(captain).name}. Press again for another.`, "ok");
    save();
  });

  function toggle(id) {
    if (picked.has(id)) {
      picked.delete(id);
      if (captain === id) captain = null;
    } else if (picked.size >= data.teamSize) {
      show(`You already have ${data.teamSize} players. Remove one first.`, "error");
      return;
    } else if (clubFull(byId.get(id))) {
      show(`You already have ${data.maxPerClub} players from ${byId.get(id).club}. That's the most from one club.`, "error");
      return;
    } else {
      picked.add(id);
    }
    show("");
    render();
    save();
  }

  const resetAndRender = () => { shown = PAGE; renderList(); };
  filter.addEventListener("input", resetAndRender);
  clubSelect.addEventListener("change", resetAndRender);
  kindSelect.addEventListener("change", resetAndRender);
  sortSelect.addEventListener("change", resetAndRender);
  affordable.addEventListener("change", resetAndRender);
  $("more").addEventListener("click", () => { shown += PAGE; renderList(); });

  // Saving as you go. Every change is sent; if one is on its way, the latest
  // picks are sent as soon as it returns, so saves never cross over.
  const saveState = $("save-state");
  let saving = false, again = false, nameChanged = false;
  const status = (text, kind) => { saveState.textContent = text; saveState.className = `save-state ${kind || ""}`; };

  function describe(result) {
    const gw = result.applies_from ? ` from gameweek ${result.applies_from.number}` : "";
    if (result.complete) return [`Saved. This XI plays${gw}.`, "ok"];
    if (result.has_xi) return [`Saved. ${result.problem} Until then your last complete XI plays.`, "todo"];
    return [`Saved. ${result.problem} Your team plays once its XI is complete.`, "todo"];
  }

  async function save() {
    if (saving) { again = true; return; }
    saving = true;
    status("Saving…", "busy");
    const body = { player_ids: [...picked], captain_id: captain };
    if (nameChanged) body.name = nameInput.value;
    try {
      const res = await fetch("/api/teams/me/picks", {
        method: "PUT",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
        credentials: "same-origin",
        body: JSON.stringify(body),
      });
      const result = await res.json().catch(() => ({}));
      if (!res.ok) {
        const detail = Array.isArray(result.detail) ? result.detail.map(d => d.msg).join("; ") : result.detail;
        status(res.status === 401 ? "You've been signed out. Sign in again to save." :
               detail || "Not saved. Something went wrong: try again.", "error");
        if (res.status === 400 && body.name !== undefined) nameInput.value = data.teamName;
      } else {
        if (body.name !== undefined) nameChanged = false;
        data.teamName = result.name;
        if (!nameInput.value.trim()) nameInput.value = result.name;
        data.hasTeam = true;
        status(...describe(result));
      }
    } catch {
      status("Not saved: couldn't reach the server. Check your connection; your next change will try again.", "error");
    } finally {
      saving = false;
      if (again) { again = false; save(); }
    }
  }

  nameInput.addEventListener("change", () => {
    if (!data.hasTeam && !picked.size) return;   // saved with the first pick
    nameChanged = true;
    save();
  });
  nameInput.addEventListener("input", () => { nameChanged = true; });
  form.addEventListener("submit", event => { event.preventDefault(); save(); });   // Enter in the name box

  if (data.isDraft) {
    status(data.hasXI ? "Your changes aren't a complete XI yet, so your last complete XI still plays."
                      : "Your team plays once its XI is complete.", "todo");
  }

  render();
})();
