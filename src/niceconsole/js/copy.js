// Copying from the cells (a classic script: the toolbar handlers call these globals):
// the copy buttons of the code and the outputs, and a context menu for image outputs.
(() => {
  async function writeText(text) {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return;
    }
    // fallback for insecure origins, which have no Clipboard API
    const active = document.activeElement;
    const area = document.createElement("textarea");
    area.value = text;
    area.style.cssText = "position: fixed; top: 0; left: 0; opacity: 0;";
    document.body.appendChild(area);
    area.select();
    try {
      if (!document.execCommand("copy")) throw new Error("copy command failed");
    } finally {
      area.remove();
      active?.focus?.();
    }
  }

  // The image as a PNG blob: the clipboard only takes PNG, so other formats are converted.
  async function pngBlob(img) {
    const src = img.currentSrc || img.src;
    if (src.startsWith("data:image/png")) return (await fetch(src)).blob();
    const image = new Image();
    image.src = src;
    await image.decode();
    const scale = src.startsWith("data:image/svg") ? Math.max(2, window.devicePixelRatio) : 1;
    const canvas = document.createElement("canvas");
    canvas.width = Math.round((image.naturalWidth || img.clientWidth) * scale);
    canvas.height = Math.round((image.naturalHeight || img.clientHeight) * scale);
    canvas.getContext("2d").drawImage(image, 0, 0, canvas.width, canvas.height);
    return new Promise((resolve, reject) =>
      canvas.toBlob((blob) => (blob ? resolve(blob) : reject(new Error("conversion to PNG failed"))), "image/png"),
    );
  }

  async function writeImage(img) {
    if (!navigator.clipboard?.write || typeof ClipboardItem === "undefined") {
      throw new Error("copying images is not supported by this browser");
    }
    // pass the promise itself, so that the copy still counts as a user action (Safari)
    await navigator.clipboard.write([new ClipboardItem({ "image/png": pngBlob(img) })]);
  }

  function flash(button, icon) {
    const element = button.querySelector(".material-icons");
    if (!element) return;
    element.dataset.icon ??= element.textContent;
    element.textContent = icon;
    clearTimeout(button._ncTimer);
    button._ncTimer = setTimeout(() => (element.textContent = element.dataset.icon), 1200);
  }

  // the code of the cell, or the text of its outputs (tables are copied as tab-separated rows)
  function cellText(cell, what) {
    if (what === "code") return cell.querySelector(".nc-code")?.innerText ?? "";
    return [...cell.querySelectorAll(".nc-outputs > .nc-output-row > .nc-output-body")]
      .map((body) => body.innerText.replace(/\n+$/, ""))
      .filter((text) => text)
      .join("\n");
  }

  window.ncCopy = async (button, what) => {
    try {
      const cell = button.closest(".nc-cell");
      if (!cell) return;
      const text = cellText(cell, what);
      const image = what === "output" && !text ? cell.querySelector(".nc-outputs img.nc-image") : null;
      if (image) await writeImage(image); // an output without text, e.g. a figure
      else await writeText(text);
      flash(button, "check");
    } catch (error) {
      console.error("niceconsole: copying failed", error);
      flash(button, "error_outline");
    }
  };

  // --- context menu of image outputs (Shift + right click: the browser's own menu) ---
  let menu = null;

  function closeMenu() {
    menu?.remove();
    menu = null;
  }

  function openMenu(x, y, items) {
    closeMenu();
    menu = document.createElement("div");
    menu.className = "nc-context-menu";
    menu.setAttribute("role", "menu");
    for (const item of items) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "nc-context-item";
      button.setAttribute("role", "menuitem");
      button.innerHTML = '<i class="material-icons"></i><span></span>';
      const setLabel = (icon, label) => {
        button.querySelector(".material-icons").textContent = icon;
        button.querySelector("span").textContent = label;
      };
      setLabel(item.icon, item.label);
      button.addEventListener("mousedown", (event) => event.preventDefault()); // keep the focus
      button.addEventListener("click", () => item.action(setLabel));
      menu.appendChild(button);
    }
    document.body.appendChild(menu);
    const rect = menu.getBoundingClientRect();
    menu.style.left = `${Math.max(0, Math.min(x, window.innerWidth - rect.width - 4))}px`;
    menu.style.top = `${Math.max(0, Math.min(y, window.innerHeight - rect.height - 4))}px`;
  }

  document.addEventListener("contextmenu", (event) => {
    const img = event.target.closest?.(".nc-outputs img.nc-image");
    if (!img || event.shiftKey) return;
    event.preventDefault();
    openMenu(event.clientX, event.clientY, [
      {
        icon: "content_copy",
        label: "Copy image",
        action: async (setLabel) => {
          const shown = menu;
          try {
            await writeImage(img);
            setLabel("check", "Copied");
            setTimeout(() => menu === shown && closeMenu(), 600);
          } catch (error) {
            console.error("niceconsole: copying the image failed", error);
            setLabel("error_outline", "Copying failed");
            setTimeout(() => menu === shown && closeMenu(), 1500);
          }
        },
      },
    ]);
  });
  document.addEventListener("mousedown", (event) => menu && !menu.contains(event.target) && closeMenu(), true);
  document.addEventListener(
    "keydown",
    (event) => {
      if (menu && event.key === "Escape") {
        event.stopPropagation();
        event.preventDefault();
        closeMenu();
      }
    },
    true,
  );
  window.addEventListener("blur", closeMenu);
  window.addEventListener("resize", closeMenu);
  document.addEventListener("scroll", closeMenu, true);
})();
