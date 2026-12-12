// In the native window without a title bar (see _window.py), the header replaces
// it: body.nc-frameless shows the window buttons and makes the header draggable.
(function () {
  let started = false;

  async function start() {
    const api = window.pywebview?.api;
    if (started || !api?.frameless) return;
    started = true;
    if (!(await api.frameless())) return;
    document.body.classList.add("nc-frameless");
    const update = async () => {
      document.body.classList.toggle("nc-maximized", await api.maximized());
    };
    window.addEventListener("resize", update);
    update();
  }

  window.addEventListener("pywebviewready", start);
  if (document.readyState !== "loading") start();
  else document.addEventListener("DOMContentLoaded", start);
})();

// the window buttons in the header
function ncWindowButton(event) {
  const button = event.target.closest("button[data-window]");
  if (button) window.pywebview?.api?.[button.dataset.window]();
}
