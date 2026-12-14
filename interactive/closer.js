// Look closer: a photograph with numbered details. Choosing one flies in to it.
export default function ({ data, parentElement }) {
  const root = parentElement.querySelector(".root");
  if (!firstRun(root)) return;
  let scale = 1, x = 0.5, y = 0.5; // what the view is centred on, as a fraction of the photograph

  const img = el("img", { src: data.image, alt: data.name, draggable: "false" });
  const dots = data.spots.map((spot, n) => {
    const dot = el("button", { class: "dot", "aria-label": spot.title, onclick: () => choose(n) }, n + 1);
    dot.style.left = `${spot.x}%`;
    dot.style.top = `${spot.y}%`;
    return dot;
  });
  const layer = el("div", { class: "layer" }, img, ...dots);
  const stage = el("div", { class: "stage" }, layer);
  stage.style.aspectRatio = Math.min(data.shape, 1.9);

  const place = () => {
    const [w, h] = [stage.clientWidth, stage.clientHeight];
    const layerWidth = Math.max(w, h * data.shape) * scale;
    const layerHeight = layerWidth / data.shape;
    const left = Math.min(0, Math.max(w - layerWidth, w / 2 - x * layerWidth));
    const top = Math.min(0, Math.max(h - layerHeight, h / 2 - y * layerHeight));
    x = (w / 2 - left) / layerWidth;
    y = (h / 2 - top) / layerHeight;
    layer.style.width = `${layerWidth / scale}px`;
    layer.style.transform = `translate(${left}px, ${top}px) scale(${scale})`;
    layer.style.setProperty("--shrink", 1 / scale);
    stage.classList.toggle("near", scale > 1);
  };

  // The sharp version is only fetched once somebody zooms.
  const sharpen = () => {
    if (img.dataset.sharp) return;
    img.dataset.sharp = "yes";
    const large = new Image();
    large.onload = () => { img.src = data.large; };
    large.src = data.large;
  };

  const zoom = (to) => {
    scale = Math.min(8, Math.max(1, to));
    if (scale > 1) sharpen();
    place();
  };

  const rows = data.spots.map((spot, n) => el("li", {},
    el("button", { onclick: () => choose(n) }, el("span", { class: "number" }, n + 1), spot.title),
    el("div", { class: "note" }, quotation(spot))));

  const choose = (n) => {
    rows.forEach((row, i) => row.classList.toggle("open", i === n));
    dots.forEach((dot, i) => dot.classList.toggle("chosen", i === n));
    if (n === null) { [x, y] = [0.5, 0.5]; zoom(1); return; }
    const spot = data.spots[n];
    [x, y] = [spot.x / 100, spot.y / 100];
    zoom(spot.zoom);
    stage.scrollIntoView({ block: "nearest", behavior: "smooth" });
  };

  let held = null;
  stage.onpointerdown = (event) => {
    if (scale === 1 || event.target.closest("button")) return;
    held = [event.clientX, event.clientY];
    stage.setPointerCapture(event.pointerId);
    stage.classList.add("held");
  };
  stage.onpointermove = (event) => {
    if (!held) return;
    x -= (event.clientX - held[0]) / (layer.offsetWidth * scale);
    y -= (event.clientY - held[1]) / (layer.offsetHeight * scale);
    held = [event.clientX, event.clientY];
    place();
  };
  stage.onpointerup = stage.onpointercancel = () => { held = null; stage.classList.remove("held"); };

  root.append(el("div", { class: "closer" },
    el("div", {},
      stage,
      el("div", { class: "under" },
        el("div", { class: "actions" },
          el("button", { "aria-label": "Zoom in", onclick: () => zoom(scale * 1.6) }, "+"),
          el("button", { "aria-label": "Zoom out", onclick: () => zoom(scale / 1.6) }, "−"),
          el("button", { onclick: () => choose(null) }, "Whole photograph")),
        credit(data))),
    el("ol", { class: "spots" }, ...rows)));
  rows[0].classList.add("open");
  new ResizeObserver(place).observe(stage);
}
