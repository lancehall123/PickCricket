// Live countdowns: any element with data-deadline (ISO UTC) and child <b data-unit="d|h|m|s">.
(() => {
  const boxes = [...document.querySelectorAll("[data-deadline]")];
  if (!boxes.length) return;
  const tick = () => {
    const now = Date.now();
    for (const box of boxes) {
      let left = Math.max(0, Math.floor((Date.parse(box.dataset.deadline) - now) / 1000));
      const parts = { d: Math.floor(left / 86400), h: Math.floor(left / 3600) % 24, m: Math.floor(left / 60) % 60, s: left % 60 };
      for (const el of box.querySelectorAll("[data-unit]")) {
        el.textContent = String(parts[el.dataset.unit]).padStart(2, "0");
      }
      if (left === 0) box.classList.add("passed");
    }
  };
  tick();
  setInterval(tick, 1000);
})();
