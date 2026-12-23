// Sortable, filterable player list on /players.
(() => {
  const players = JSON.parse(document.getElementById("players-data").textContent);
  const table = document.getElementById("players-table");
  const body = table.querySelector("tbody");
  const filter = document.getElementById("player-filter");
  const clubSelect = document.getElementById("club-filter");
  const count = document.getElementById("player-count");
  const LIMIT = 150;
  let sortKey = "total_points";
  let ascending = false;

  for (const club of [...new Set(players.map(p => p.club).filter(Boolean))].sort()) {
    clubSelect.append(new Option(club, club));
  }

  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function render() {
    const q = filter.value.trim().toLowerCase();
    const club = clubSelect.value;
    const rows = players
      .filter(p => (!club || p.club === club) && (!q || `${p.name} ${p.team ?? ""}`.toLowerCase().includes(q)))
      .sort((a, b) => {
        const x = a[sortKey] ?? "", y = b[sortKey] ?? "";
        const order = typeof x === "number" ? x - y : String(x).localeCompare(String(y));
        return ascending ? order : -order;
      });
    body.replaceChildren(...rows.slice(0, LIMIT).map(p => {
      const tr = el("tr");
      const who = el("td", "team-cell");
      const link = el("a", "player-link", p.name);
      link.href = `/players/${encodeURIComponent(p.id)}`;
      const ROLES = { batter: ["BAT", "Batter"], bowler: ["BOWL", "Bowler"], allrounder: ["AR", "All-rounder"] };
      const extra = [];
      if (ROLES[p.role]) { const t = el("span", "tag tag-role", ROLES[p.role][0]); t.title = ROLES[p.role][1]; extra.push(t); }
      if (p.womens) { const t = el("span", "tag tag-w", "W"); t.title = "Plays women's cricket"; extra.push(t); }
      if (p.junior) { const t = el("span", "tag tag-j", "J"); t.title = "Plays junior cricket"; extra.push(t); }
      who.append(link, ...extra, el("small", "only-sm", [p.club, p.side].filter(Boolean).join(" · ")));
      const clubCell = el("td", "team-cell hide-sm");
      clubCell.append(el("span", "", p.club), el("small", "", p.side));
      const price = el("td", "num");
      price.append(el("span", "pill cost", p.cost.toFixed(1)));
      tr.append(who, clubCell, el("td", "num points", p.total_points), price);
      return tr;
    }));
    count.textContent = rows.length > LIMIT
      ? `Showing ${LIMIT} of ${rows.length} players. Search to narrow it down.`
      : `${rows.length} player${rows.length === 1 ? "" : "s"}`;
    for (const th of table.querySelectorAll("th.sortable")) {
      if (th.dataset.key === sortKey) th.setAttribute("aria-sort", ascending ? "ascending" : "descending");
      else th.removeAttribute("aria-sort");
    }
  }

  for (const th of table.querySelectorAll("th.sortable")) {
    th.tabIndex = 0;
    const sort = () => {
      if (sortKey === th.dataset.key) ascending = !ascending;
      else { sortKey = th.dataset.key; ascending = th.dataset.key === "name" || th.dataset.key === "club"; }
      render();
    };
    th.addEventListener("click", sort);
    th.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); sort(); } });
  }
  filter.addEventListener("input", render);
  clubSelect.addEventListener("change", render);
  render();
})();
