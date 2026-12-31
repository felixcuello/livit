// Script that the stores load in their pages (/embed.js). It does two things:
// - A button with data-livit-key opens the try-on in a window, with the product of data-livit-sku.
// - On phones, an inserted try-on (an iframe of /embed) can take the whole screen while it is used.
(() => {
  if (window.livitEmbed) return; // the store may paste the script more than once
  window.livitEmbed = true;
  const LIVIT = new URL(document.currentScript.src).origin;
  const dialogs = new Map();
  let expanded = null; // { frame, style, overflow }

  const CSS = `
    dialog { width: min(1120px, calc(100vw - 32px)); height: min(780px, calc(100dvh - 32px)); max-width: none; max-height: none; padding: 0; border: 0; border-radius: 12px; overflow: hidden; background: #fff; }
    dialog::backdrop { background: rgb(0 0 0 / .6); }
    iframe { display: block; width: 100%; height: 100%; border: 0; }
    button { position: absolute; top: 8px; right: 10px; width: 44px; height: 44px; border: 0; border-radius: 8px; background: #fff; color: #1d2321; font: 18px/1 system-ui, sans-serif; cursor: pointer; }
    button:hover { background: #f4f6f5; }
    @media (max-width: 759px) { dialog { width: 100vw; height: 100dvh; margin: 0; border-radius: 0; } }
  `;

  function makeDialog(key, sku) {
    const url = new URL("/embed", LIVIT);
    url.searchParams.set("key", key);
    url.searchParams.set("mode", "dialog");
    if (sku) url.searchParams.set("sku", sku);
    // The shadow root keeps the styles of the store away from the window, and the other way around.
    const host = document.createElement("div");
    const root = host.attachShadow({ mode: "open" });
    const sheet = new CSSStyleSheet();
    sheet.replaceSync(CSS);
    root.adoptedStyleSheets = [sheet];
    const dialog = document.createElement("dialog");
    dialog.setAttribute("aria-label", "Probalo en tu ambiente");
    const frame = document.createElement("iframe");
    frame.src = url;
    frame.title = "Probalo en tu ambiente";
    const close = document.createElement("button");
    close.type = "button";
    close.textContent = "✕";
    close.setAttribute("aria-label", "Cerrar");
    close.addEventListener("click", () => dialog.close());
    dialog.addEventListener("click", (event) => {
      if (event.target === dialog) dialog.close(); // a click outside the window
    });
    dialog.addEventListener("close", () => (document.documentElement.style.overflow = dialog.pageOverflow));
    dialog.append(close, frame);
    root.append(dialog);
    document.body.append(host);
    return { dialog, frame };
  }

  document.addEventListener("click", (event) => {
    const button = event.target.closest?.("[data-livit-key]");
    if (!button) return;
    event.preventDefault();
    const { livitKey, livitSku = "" } = button.dataset;
    const id = `${livitKey} ${livitSku}`;
    // The window is kept, so whoever closes it by mistake does not lose the photo.
    if (!dialogs.has(id)) dialogs.set(id, makeDialog(livitKey, livitSku));
    const { dialog } = dialogs.get(id);
    dialog.pageOverflow = document.documentElement.style.overflow;
    document.documentElement.style.overflow = "hidden";
    dialog.showModal();
  });

  function expand(frame) {
    if (expanded) return;
    expanded = { frame, style: frame.getAttribute("style"), overflow: document.documentElement.style.overflow };
    Object.assign(frame.style, {
      position: "fixed", inset: "0", width: "100vw", height: "100dvh", maxWidth: "none", maxHeight: "none",
      minHeight: "0", margin: "0", padding: "0", border: "0", borderRadius: "0", background: "#fff", zIndex: "2147483647",
    });
    // As a popover the frame is above everything, even inside a container with its own layers.
    if (frame.showPopover) {
      frame.popover = "manual";
      frame.showPopover();
    }
    document.documentElement.style.overflow = "hidden";
    frame.contentWindow.postMessage({ livit: "expanded" }, LIVIT);
  }

  function collapse() {
    const { frame, style, overflow } = expanded;
    expanded = null;
    if (frame.popover) frame.popover = null;
    if (style === null) frame.removeAttribute("style");
    else frame.setAttribute("style", style);
    document.documentElement.style.overflow = overflow;
    frame.contentWindow.postMessage({ livit: "collapsed" }, LIVIT);
    frame.scrollIntoView({ block: "nearest" });
  }

  window.addEventListener("message", (event) => {
    if (event.origin !== LIVIT) return;
    if (event.data?.livit === "expand") {
      const frame = [...document.querySelectorAll("iframe")].find((item) => item.contentWindow === event.source);
      if (frame) expand(frame);
    } else if (event.data?.livit === "close") {
      for (const { dialog, frame } of dialogs.values()) {
        if (frame.contentWindow === event.source) dialog.close();
      }
      if (expanded?.frame.contentWindow === event.source) collapse();
    }
  });
})();
