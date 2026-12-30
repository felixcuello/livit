// Light, dark or system colors for the Livit pages. Loaded in <head>, so the page never flashes the other theme.
(() => {
  const KEY = "livit-theme";
  const root = document.documentElement;

  // Storage can be blocked by the browser; the choice then lasts until the page is left.
  function savedTheme() {
    try {
      return localStorage.getItem(KEY);
    } catch {
      return null;
    }
  }

  function apply(theme) {
    // Without the attribute the page follows the system.
    if (theme === "light" || theme === "dark") {
      root.dataset.theme = theme;
    } else {
      delete root.dataset.theme;
    }
    const select = document.querySelector("[data-theme-select]");
    if (select) {
      select.value = root.dataset.theme ?? "system";
    }
    document.dispatchEvent(new Event("themechange"));
  }

  apply(savedTheme());

  document.addEventListener("DOMContentLoaded", () => {
    apply(savedTheme());
    document.querySelector("[data-theme-select]").addEventListener("change", (event) => {
      try {
        localStorage.setItem(KEY, event.target.value);
      } catch {
        // Nothing to do: the choice still applies to this page.
      }
      apply(event.target.value);
    });
  });

  // Other open tabs, and the system itself, can change the theme too.
  window.addEventListener("storage", (event) => {
    if (event.key === KEY) {
      apply(event.newValue);
    }
  });
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => {
    document.dispatchEvent(new Event("themechange"));
  });
})();
