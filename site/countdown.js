(() => {
  const timer = document.querySelector("[data-countdown]");
  const deadline = Date.parse(timer.dateTime);
  if (!Number.isFinite(deadline)) return;

  function update() {
    const remaining = Math.max(0, Math.ceil((deadline - Date.now()) / 1000));
    if (remaining === 0) {
      timer.textContent = "Drop time reached";
      document.querySelector(".drop-refresh").hidden = false;
      return;
    }

    const days = Math.floor(remaining / 86400);
    const hours = Math.floor(remaining / 3600) % 24;
    const minutes = Math.floor(remaining / 60) % 60;
    const seconds = remaining % 60;
    const pad = (value) => String(value).padStart(2, "0");
    timer.textContent = days + "d " + pad(hours) + "h " + pad(minutes) + "m " + pad(seconds) + "s";
    window.setTimeout(update, 1000);
  }

  timer.hidden = false;
  update();
})();
