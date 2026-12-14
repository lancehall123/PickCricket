// Team picker on /my-team. Data comes from the JSON block in the page.
(() => {
  const data = JSON.parse(document.getElementById("picker-data").textContent);
  const form = document.getElementById("picker");
  const csrf = form.dataset.csrf;
  const byId = new Map(data.players.map(p => [p.id, p]));
  const picked = new Set(Object.keys(data.selected).map(Number));
  let captain = Number(Object.keys(data.selected).find(k => data.selected[k])) || null;

  const rows = document.getElementById("player-rows");
  const message = document.getElementById("message");
  const nameInput = document.getElementById("team-name");
  const filter = document.getElementById("filter");
  nameInput.value = data.teamName;

  const show = (text, kind) => { message.textContent = text; message.className = `flash ${kind || ""}`; };
  const spent = () => [...picked].reduce((sum, id) => sum + byId.get(id).cost, 0);

  function td(text, cls) {
    const cell = document.createElement("td");
    if (cls) cell.className = cls;
    cell.textContent = text;
    return cell;
  }

  function renderSquad() {
    const squad = document.getElementById("squad");
    squad.replaceChildren();
    const ids = [...picked].sort((a, b) => byId.get(b).cost - byId.get(a).cost);
    for (const id of ids) {
      const li = document.createElement("li");
      li.textContent = byId.get(id).name + (id === captain ? " (C)" : "");
      squad.append(li);
    }
    for (let i = ids.length; i < data.teamSize; i++) {
      const li = document.createElement("li");
      li.className = "empty";
      li.textContent = "empty";
      squad.append(li);
    }
  }

  function renderRows() {
    rows.replaceChildren();
    const q = filter.value.trim().toLowerCase();
    for (const p of data.players) {
      const isPicked = picked.has(p.id);
      if (q && !isPicked && !`${p.name} ${p.team ?? ""}`.toLowerCase().includes(q)) continue;
      const tr = document.createElement("tr");
      if (isPicked) tr.className = "picked";

      const pick = document.createElement("input");
      pick.type = "checkbox";
      pick.checked = isPicked;
      pick.setAttribute("aria-label", `Pick ${p.name}`);
      pick.addEventListener("change", () => toggle(p.id, pick.checked));
      const pickCell = document.createElement("td");
      pickCell.append(pick);

      const cap = document.createElement("input");
      cap.type = "radio";
      cap.name = "captain";
      cap.disabled = !isPicked;
      cap.checked = captain === p.id;
      cap.setAttribute("aria-label", `Make ${p.name} captain`);
      cap.addEventListener("change", () => { captain = p.id; render(); });
      const capCell = document.createElement("td");
      capCell.append(cap);

      tr.append(pickCell, capCell, td(p.name), td(p.team ?? "", "hide-sm"),
                td(p.total_points, "num"), td(p.cost.toFixed(1), "num"));
      rows.append(tr);
    }
  }

  function render() {
    renderSquad();
    renderRows();
    document.getElementById("count").textContent = picked.size;
    const total = spent();
    const spentEl = document.getElementById("spent");
    spentEl.textContent = total.toFixed(1);
    spentEl.className = total > data.budget + 1e-9 ? "over" : "";
    document.getElementById("captain-name").textContent = captain ? byId.get(captain).name : "none";
  }

  function toggle(id, on) {
    if (on && picked.size >= data.teamSize) {
      show(`You already have ${data.teamSize} players. Remove one first.`, "error");
      render();
      return;
    }
    if (on) picked.add(id); else picked.delete(id);
    if (!on && captain === id) captain = null;
    show("");
    render();
  }

  filter.addEventListener("input", renderRows);

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = document.getElementById("save");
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
