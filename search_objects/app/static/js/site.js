// Before and after slider of the home page.
const INTRO_FROM = 75;
const INTRO_MS = 1600;

document.querySelectorAll("[data-compare]").forEach((figure) => {
  const range = figure.querySelector("input");
  const update = () => figure.style.setProperty("--split", `${range.value}%`);
  let touched = false;
  range.addEventListener("input", () => {
    touched = true;
    update();
  });

  // Uncovers the new product once, so people notice what changed before touching anything.
  const target = Number(range.value);
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) {
    update();
    return;
  }
  const start = performance.now() + 500;
  const step = (now) => {
    if (touched) {
      return;
    }
    const progress = Math.min(Math.max((now - start) / INTRO_MS, 0), 1);
    const eased = 1 - (1 - progress) ** 3;
    range.value = INTRO_FROM + (target - INTRO_FROM) * eased;
    update();
    if (progress < 1) {
      requestAnimationFrame(step);
    }
  };
  requestAnimationFrame(step);
});
