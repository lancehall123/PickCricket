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
  const filter = $("filter"), clubSelect = $("club"), sortSelect = $("sort"), affordable = $("affordable");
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

  function renderSheet() {
    const squad = $("squad");
    squad.replaceChildren();
    const ids = [...picked].sort((a, b) => byId.get(b).cost - byId.get(a).cost);
    ids.forEach((id, i) => {
      const p = byId.get(id);
      const li = el("li", "slot" + (id === captain ? " is-captain" : ""));
      const who = el("span", "who");
      who.append(el("b", "", p.name), el("small", "", sideOf(p)));
      const cap = el("button", "icon-btn cap-btn", "C");
      cap.type = "button";
      cap.setAttribute("aria-pressed", String(id === captain));
      cap.setAttribute("aria-label", `Make ${p.name} captain`);
      cap.addEventListener("click", () => { captain = id; render(); });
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
  }

  function visiblePlayers() {
    const q = filter.value.trim().toLowerCase();
    const club = clubSelect.value;
    const left = data.budget - spent();
    const list = data.players.filter(p =>
      (!club || p.club === club) &&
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
      nameLine.append(name);
      who.append(nameLine, el("small", "", sideOf(p)));
      const pts = el("span", "pts", p.total_points);
      pts.append(el("small", "", "pts"));
      const full = !isPicked && picked.size >= data.teamSize;
      const add = el("button", "button small add-btn" + (isPicked ? " added" : full ? " full" : ""), isPicked ? "Remove" : "Add");
      if (full) add.title = `Your XI is full. Remove a player first.`;
      add.type = "button";
      add.setAttribute("aria-label", `${isPicked ? "Remove" : "Add"} ${p.name}`);
      add.addEventListener("click", () => toggle(p.id));
      li.append(who, pts, el("span", "pill cost", p.cost.toFixed(1)), add);
      rows.append(li);
    }
    $("more-wrap").hidden = list.length <= shown;
  }

  function render() { renderSheet(); renderList(); }

  function toggle(id) {
    if (picked.has(id)) {
      picked.delete(id);
      if (captain === id) captain = null;
    } else if (picked.size >= data.teamSize) {
      show(`You already have ${data.teamSize} players. Remove one first.`, "error");
      return;
    } else {
      picked.add(id);
    }
    show("");
    render();
  }

  const resetAndRender = () => { shown = PAGE; renderList(); };
  filter.addEventListener("input", resetAndRender);
  clubSelect.addEventListener("change", resetAndRender);
  sortSelect.addEventListener("change", resetAndRender);
  affordable.addEventListener("change", resetAndRender);
  $("more").addEventListener("click", () => { shown += PAGE; renderList(); });

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = $("save");
    button.disabled = true;
    const body = { name: nameInput.value, player_ids: [...picked], captain_id: captain };
    try {
      const res = await fetch(data.hasTeam ? "/api/teams/me" : "/api/teams", {
        method: data.hasTeam ? "PUT" : "POST",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
        credentials: "same-origin",
        body: JSON.stringify(body),
      });
      const result = await res.json().catch(() => ({}));
      if (!res.ok) {
        const detail = Array.isArray(result.detail) ? result.detail.map(d => d.msg).join("; ") : result.detail;
        show(detail || "Something went wrong. Try again.", "error");
        return;
      }
      if (!data.hasTeam) {
        window.location.reload();
        return;
      }
      const gw = result.applies_from;
      show(gw ? `Saved. Your team counts from gameweek ${gw.number}.` : "Saved.", "ok");
    } catch {
      show("Could not reach the server. Check your connection and try again.", "error");
    } finally {
      button.disabled = false;
    }
  });

  render();
})();
