// The embedded try-on: photo, objects, products and the new image. It only talks to the API of Livit.
(() => {
  const $ = (id) => document.getElementById(id);
  const { token, sku, color, textColor } = document.body.dataset;
  const app = $("app");
  const MAX_SIDE = 2048;
  const NARROW = 640;
  // The detector's labels have no accents; these are the ones that need them.
  const NAMES = { "griferia cocina": "grifería", ceramico: "cerámico", ceramicos: "cerámicos" };

  document.documentElement.style.setProperty("--brand", color);
  document.documentElement.style.setProperty("--on-brand", textColor);

  let viewed = null; // the product of the page where the button was
  let visit = null;
  let photo = null; // { blob, url, width, height }
  let objects = [];
  let chosen = null;
  let changes = []; // { blob, url, product }, oldest first
  let productsText = "";
  let comparing = false;
  let busy = false;
  let round = 0; // answers that belong to an earlier photo are dropped

  class UserError extends Error {}

  const nameOf = (label) => {
    const name = NAMES[label] || label;
    return name[0].toUpperCase() + name.slice(1);
  };
  const plain = (text) => text.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();
  const tellStore = (message) => window.parent.postMessage({ livit: message }, "*");

  function messageFor(status, code) {
    if (code === "rate_limited") return "Hay mucha gente usando el probador. Probá de nuevo en un minuto.";
    if (code === "detector_loading") return "El probador se está preparando. Probá de nuevo en unos minutos.";
    if (code === "embed_expired") return "El probador estuvo abierto mucho tiempo. Volvé a cargar la página.";
    if (code === "invalid_image") return "No pudimos leer la foto. Probá con otra.";
    if (code === "replacement_failed") return "No pudimos generar la imagen. Probá de nuevo.";
    if (status === 413) return "La foto es demasiado pesada. Probá con otra.";
    return "El probador no está disponible en este momento.";
  }

  async function call(path, form) {
    const headers = { Authorization: `Bearer ${token}` };
    if (visit) headers["X-Livit-Visit"] = visit;
    let response;
    try {
      response = await fetch(`/v1/${path}`, { method: form ? "POST" : "GET", headers, body: form });
    } catch {
      throw new UserError("No hay conexión. Revisá tu internet y probá de nuevo.");
    }
    if (response.ok) return response;
    const answer = await response.json().catch(() => null);
    throw new UserError(messageFor(response.status, answer?.error?.code));
  }

  function showError(error) {
    if (error && !(error instanceof UserError)) console.error(error);
    $("error").textContent = error instanceof UserError ? error.message : "Algo salió mal. Probá de nuevo.";
    $("error").hidden = !error;
    if (error) $("error").scrollIntoView({ block: "nearest" });
  }

  function setBusy(text) {
    busy = Boolean(text);
    $("busy").textContent = text || "";
    render();
  }

  // Redraws the photo straightened (phones store the rotation apart) and not too big.
  async function readPhoto(file) {
    let bitmap;
    try {
      bitmap = await createImageBitmap(file, { imageOrientation: "from-image" });
    } catch {
      throw new UserError("No pudimos leer la foto. Probá con una en formato JPG o PNG.");
    }
    const scale = Math.min(1, MAX_SIDE / Math.max(bitmap.width, bitmap.height));
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(bitmap.width * scale);
    canvas.height = Math.round(bitmap.height * scale);
    const context = canvas.getContext("2d");
    context.fillStyle = "#fff"; // JPEG has no transparency
    context.fillRect(0, 0, canvas.width, canvas.height);
    context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    bitmap.close();
    const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.9));
    if (!blob) throw new UserError("No pudimos leer la foto. Probá con otra.");
    return { blob, url: URL.createObjectURL(blob), width: canvas.width, height: canvas.height };
  }

  async function usePhoto(file) {
    showError(null);
    const mine = ++round;
    try {
      const next = await readPhoto(file);
      if (mine !== round) return URL.revokeObjectURL(next.url);
      if (photo) URL.revokeObjectURL(photo.url);
      changes.forEach((change) => URL.revokeObjectURL(change.url));
      [photo, objects, chosen, changes, comparing] = [next, [], null, [], false];
      showProducts([]);
      $("stage").style.setProperty("--ratio", photo.width / photo.height);
      setBusy("Buscando los objetos de tu foto…");
      const form = new FormData();
      form.append("image", photo.blob, "foto.jpg");
      const found = await (await call("detect", form)).json();
      if (mine !== round) return;
      visit = found.visit_id || visit;
      // The big ones go first, so the small ones stay on top and can be touched.
      const area = ({ box }) => (box.xmax - box.xmin) * (box.ymax - box.ymin);
      objects = found.objects.sort((a, b) => area(b) - area(a));
      setBusy(null);
      const fits = objects.filter(({ label }) => viewed && fitsViewed(label));
      if (fits.length === 1) await choose(fits[0]);
    } catch (error) {
      if (mine !== round) return;
      setBusy(null);
      showError(error);
    }
  }

  const fitsViewed = (label) => plain(`${viewed.name} ${viewed.description || ""}`).includes(plain(label));

  async function choose(object) {
    if (busy) return;
    const mine = round;
    chosen = object;
    comparing = false;
    showError(null);
    showProducts([], "Buscando productos…");
    try {
      const { products } = await (await call(`products?label=${encodeURIComponent(object.label)}`)).json();
      if (mine !== round || chosen !== object) return;
      const others = products.filter((product) => product.uuid !== viewed?.uuid);
      const all = (viewed ? [viewed, ...others] : others).filter((product) => product.images.length);
      showProducts(all, all.length ? "Elegí cuál querés ver en su lugar." : "Todavía no tenemos productos para este objeto.");
    } catch (error) {
      if (mine !== round || chosen !== object) return;
      showProducts([]);
      showError(error);
    }
  }

  async function replace(product) {
    if (busy || !chosen) return;
    const mine = round;
    const form = new FormData();
    // The next change starts from the last image, so the changes add up.
    form.append("image", changes.at(-1)?.blob || photo.blob, changes.length ? "foto.png" : "foto.jpg");
    form.append("product_uuid", product.uuid);
    form.append("label", chosen.label);
    form.append("image_width", photo.width);
    form.append("image_height", photo.height);
    for (const [side, value] of Object.entries(chosen.box)) form.append(side, value);
    showError(null);
    setBusy("Preparando tu imagen. Puede tardar un minuto…");
    app.scrollTop = 0;
    try {
      const blob = await (await call("replace", form)).blob();
      if (mine !== round) return;
      changes.push({ blob, url: URL.createObjectURL(blob), product });
      chosen = null;
      comparing = true;
      setSplit(50);
      showProducts([]);
      setBusy(null);
      app.scrollTop = 0; // the photo may be out of sight on phones
    } catch (error) {
      if (mine !== round) return;
      setBusy(null);
      showError(error);
    }
  }

  function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text) node.textContent = text;
    return node;
  }

  function productLink(product, text) {
    const link = element("a", "", text);
    link.href = product.url;
    link.target = "_blank";
    link.rel = "noopener";
    return link;
  }

  // Photos are served by Livit too, whatever public address the API was told to use.
  const photoPath = (product) => new URL(product.images[0]).pathname;

  function showProducts(products, text = "") {
    productsText = text;
    $("products").replaceChildren(
      ...products.map((product) => {
        const item = element("li", "product");
        const image = element("img");
        image.src = photoPath(product);
        image.alt = "";
        image.loading = "lazy";
        const details = element("div");
        details.append(element("span", "name", product.name));
        if (product === viewed) details.append(element("span", "note", "El que estabas mirando"));
        const row = element("div", "row");
        const button = element("button", "primary try", "Probar");
        button.type = "button";
        button.setAttribute("aria-label", `Probar ${product.name}`);
        button.addEventListener("click", () => replace(product));
        row.append(button);
        if (product.url) row.append(productLink(product, "Ver producto"));
        details.append(row);
        item.append(image, details);
        return item;
      }),
    );
    render();
  }

  function drawBoxes() {
    $("boxes").replaceChildren(
      ...objects.map((object) => {
        const { xmin, ymin, xmax, ymax } = object.box;
        const box = element("button", "box");
        box.type = "button";
        box.style.left = `${(100 * xmin) / photo.width}%`;
        box.style.top = `${(100 * ymin) / photo.height}%`;
        box.style.width = `${(100 * (xmax - xmin)) / photo.width}%`;
        box.style.height = `${(100 * (ymax - ymin)) / photo.height}%`;
        box.setAttribute("aria-pressed", object === chosen);
        box.append(element("span", "", nameOf(object.label)));
        box.addEventListener("click", () => {
          choose(object).then(() => $("side").scrollIntoView({ block: "nearest", behavior: "smooth" }));
          $("side-title").focus({ preventScroll: true });
        });
        return box;
      }),
    );
  }

  function sideTexts() {
    if (busy) return ["Un momento", ""];
    if (chosen) return [nameOf(chosen.label), productsText];
    if (comparing) return ["Así quedaría", "Deslizá sobre la foto para comparar. Podés seguir cambiando objetos."];
    if (objects.length) return ["Tocá un objeto", "Elegí en la foto lo que querés cambiar."];
    return ["No encontramos objetos", "Probá con otra foto, con más luz o tomada desde más lejos."];
  }

  function render() {
    const started = Boolean(photo);
    const changed = changes.length > 0;
    app.dataset.step = started ? "try" : "start";
    $("start").hidden = started;
    $("stage-area").hidden = $("side").hidden = !started;
    if (!started) return;
    const current = changes.at(-1) || photo;
    if ($("after").src !== current.url) $("after").src = current.url;
    if ($("before").src !== photo.url) $("before").src = photo.url;
    $("before").hidden = $("slider").hidden = $("divider").hidden = !(comparing && !busy);
    $("boxes").hidden = comparing || busy;
    $("busy").hidden = !busy;
    drawBoxes();
    $("compare").hidden = $("undo").hidden = $("download").hidden = !changed || busy;
    $("compare").setAttribute("aria-pressed", comparing);
    $("compare").textContent = comparing ? "Seguir cambiando" : "Antes y después";
    $("another").disabled = busy;
    if (changed) $("download").href = current.url;
    const [title, text] = sideTexts();
    $("side-title").textContent = title;
    $("side-text").textContent = text;
    document.querySelectorAll(".try").forEach((button) => (button.disabled = busy));
    $("changes").hidden = !changed;
    $("change-list").replaceChildren(
      ...changes.map(({ product }) => {
        const item = element("li", "", `${product.name} `);
        if (product.url) item.append(productLink(product, "Ver producto"));
        return item;
      }),
    );
  }

  function setSplit(value) {
    $("slider").value = value;
    $("stage").style.setProperty("--split", `${value}%`);
  }

  function chooseFile() {
    // On a phone the space inside the store's page is small, so ask it for the whole screen.
    if (window.innerWidth < NARROW && !document.body.classList.contains("is-dialog")) tellStore("expand");
    $("file").click();
  }

  $("choose").addEventListener("click", chooseFile);
  $("another").addEventListener("click", chooseFile);
  $("file").addEventListener("change", () => {
    const [file] = $("file").files;
    $("file").value = "";
    if (file) usePhoto(file);
  });
  $("slider").addEventListener("input", () => setSplit($("slider").value));
  $("compare").addEventListener("click", () => {
    comparing = !comparing;
    chosen = null;
    showProducts([]);
  });
  $("undo").addEventListener("click", () => {
    URL.revokeObjectURL(changes.pop().url);
    comparing = changes.length > 0;
    chosen = null;
    showProducts([]);
  });
  $("close").addEventListener("click", () => tellStore("close"));
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") tellStore("close");
  });
  window.addEventListener("message", (event) => {
    if (event.source !== window.parent) return;
    if (event.data?.livit === "expanded") $("close").hidden = false;
    if (event.data?.livit === "collapsed") $("close").hidden = true;
  });

  if (sku) {
    call(`products?sku=${encodeURIComponent(sku)}`)
      .then((response) => response.json())
      .then(({ products: [product] }) => {
        if (!product.images.length) return;
        viewed = product;
        $("start-photo").src = photoPath(product);
        $("start-photo").hidden = false;
        $("start-title").textContent = "Mirá cómo queda en tu casa";
        $("start-text").textContent = `Subí una foto y probá ${product.name}.`;
      })
      .catch(() => {}); // without the product, the try-on still works with the whole catalog
  }
})();
