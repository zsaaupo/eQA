(() => {
  const status = document.querySelector("#understanding-status[data-pending]");
  if (!status) return;

  async function checkStatus() {
    try {
      const response = await fetch("?status=1", { headers: { Accept: "application/json" } });
      if (response.redirected) {
        window.location.reload();
        return;
      }
      if (!response.ok) throw new Error("Status unavailable");
      const result = await response.json();
      if (!result.pending) {
        window.location.reload();
        return;
      }
      status.textContent = result.label + "…";
    } catch (_) {
      status.textContent = "Waiting to reconnect to the analysis.";
    }
    window.setTimeout(checkStatus, 2500);
  }

  window.setTimeout(checkStatus, 2500);
})();
