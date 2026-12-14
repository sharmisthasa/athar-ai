// The photo wall: filter by subject, click to enlarge, arrow keys to browse.
export default function ({ data, parentElement, setTriggerValue }) {
  const root = parentElement.querySelector(".root");
  if (!firstRun(root)) return;
  let shown = data;
  let at = 0;

  const viewer = el("div", { class: "viewer" });
  const dialog = el("dialog", {
    "aria-label": "Photograph",
    onclick: (event) => { if (event.target === dialog) dialog.close(); },
    onkeydown: (event) => {
      if (event.key === "ArrowRight") open(at + 1);
      if (event.key === "ArrowLeft") open(at - 1);
    },
  }, viewer);

  const open = (position) => {
    at = (position + shown.length) % shown.length;
    const photo = shown[at];
    viewer.replaceChildren(
      el("img", { src: photo.image, alt: photo.name }),
      el("div", { class: "side" },
        el("div", { class: "when" }, photo.when || photo.theme),
        el("h3", { class: "name" }, photo.name),
        quotation(photo),
        credit(photo),
        el("div", { class: "actions" },
          el("button", { onclick: () => open(at - 1) }, "← Previous"),
          el("button", { onclick: () => open(at + 1) }, "Next →")),
        el("div", { class: "actions" },
          el("button", { class: "main", onclick: () => { dialog.close(); setTriggerValue("open", photo.site); } }, "Open dossier"),
          el("button", { onclick: () => dialog.close() }, "Close"))));
    if (!dialog.open) dialog.showModal();
  };

  const tiles = data.map((photo) => {
    const img = el("img", { src: photo.small, alt: "", loading: "lazy" });
    img.style.aspectRatio = photo.shape; // hold the space so the wall doesn't jump
    return el("button", { onclick: () => open(shown.indexOf(photo)) },
      img, el("span", { class: "label" }, photo.name + (photo.when ? `, ${photo.when}` : "")));
  });

  const themes = ["Everything", ...new Set(data.map((photo) => photo.theme))];
  const pills = themes.map((theme) => el("button", {
    "aria-pressed": theme === "Everything",
    onclick: () => {
      shown = data.filter((photo) => theme === "Everything" || photo.theme === theme);
      tiles.forEach((tile, i) => { tile.hidden = !shown.includes(data[i]); });
      pills.forEach((pill, i) => pill.setAttribute("aria-pressed", themes[i] === theme));
    },
  }, theme));

  root.append(
    el("div", { class: "pills" }, ...pills), el("div", { class: "wall" }, ...tiles), dialog);
}
