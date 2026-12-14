// Sortable, filterable player list on /players.
(() => {
  const players = JSON.parse(document.getElementById("players-data").textContent);
  const table = document.getElementById("players-table");
  const body = table.querySelector("tbody");
  const filter = document.getElementById("player-filter");
  let sortKey = "total_points";
  let ascending = false;

  function cell(text, cls) {
    const td = document.createElement("td");
    if (cls) td.className = cls;
    td.textContent = text;
    return td;
  }

  function render() {
    const q = filter.value.trim().toLowerCase();
    const rows = players
      .filter(p => !q || `${p.name} ${p.team ?? ""}`.toLowerCase().includes(q))
      .sort((a, b) => {
        const x = a[sortKey] ?? "", y = b[sortKey] ?? "";
        const order = typeof x === "number" ? x - y : String(x).localeCompare(String(y));
        return ascending ? order : -order;
      });
    body.replaceChildren(...rows.map(p => {
      const tr = document.createElement("tr");
      tr.append(cell(p.name), cell(p.team ?? "", "hide-sm"), cell(p.total_points, "num"), cell(p.cost.toFixed(1), "num"));
      return tr;
    }));
    for (const th of table.querySelectorAll("th.sortable")) {
      if (th.dataset.key === sortKey) th.setAttribute("aria-sort", ascending ? "ascending" : "descending");
      else th.removeAttribute("aria-sort");
    }
  }

  for (const th of table.querySelectorAll("th.sortable")) {
    th.tabIndex = 0;
    const sort = () => {
      if (sortKey === th.dataset.key) ascending = !ascending;
      else { sortKey = th.dataset.key; ascending = th.dataset.key === "name" || th.dataset.key === "team"; }
      render();
    };
    th.addEventListener("click", sort);
    th.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); sort(); } });
  }
  filter.addEventListener("input", render);
  render();
})();
