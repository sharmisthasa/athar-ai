// Two photographs of the same place; drag the line to uncover one or the other.
export default function ({ data, parentElement, setTriggerValue }) {
  const root = parentElement.querySelector(".root");
  if (!firstRun(root)) return;

  const picture = (photo, side) => {
    const img = el("img", { class: side, src: photo.image, alt: "" });
    if (photo.view) {
      const [x, y, zoom] = photo.view.split(" ");
      img.style.transformOrigin = `${x} ${y}`;
      img.style.objectPosition = `${x} ${y}`;
      img.style.scale = zoom;
      // clip-path is applied before scaling, so undo the zoom when placing the edge.
      if (side === "then") {
        img.style.clipPath =
          `inset(0 calc(100% - (var(--x) - ${x}) / ${zoom} - ${x}) 0 0)`;
      }
    }
    return img;
  };

  const show = (pair) => {
    const frame = el("div", { class: "compare" },
      picture(pair.now, "now"),
      picture(pair.then, "then"),
      el("span", { class: "tag left" }, pair.then.when),
      el("span", { class: "tag right" }, pair.now.when),
      el("div", { class: "line" }, el("span", { class: "grip" }, "◂ ▸")),
      el("input", {
        type: "range", min: 0, max: 100, value: 50,
        "aria-label": `Drag between ${pair.then.when} and ${pair.now.when}`,
        oninput: (event) => frame.style.setProperty("--x", `${event.target.value}%`),
      }));
    const pills = el("div", { class: "pills" }, ...data.map((other) =>
      el("button", { "aria-pressed": other === pair, onclick: () => show(other) }, other.title)));
    root.replaceChildren(el("div", { class: "compare-layout" },
      frame,
      el("div", { class: "side" },
        pills,
        el("h3", { class: "name" }, pair.title),
        quotation(pair),
        credit(pair.then),
        credit(pair.now),
        el("div", { class: "actions" },
          el("button", { onclick: () => setTriggerValue("open", pair.site) }, "Open dossier")))));
  };
  show(data[0]);
}
