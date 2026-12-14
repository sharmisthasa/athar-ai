// Guess the place from a close-up. Stepping back shows more but costs a point.
const ROUNDS = 5;

function shuffled(items) {
  const copy = [...items];
  for (let i = copy.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [copy[i], copy[j]] = [copy[j], copy[i]];
  }
  return copy;
}

export default function ({ data, parentElement, setTriggerValue }) {
  const root = parentElement.querySelector(".root");
  if (!firstRun(root)) return;
  const { photos, places } = data;
  let round, points, queue;

  // The picture stays in place while the panel beside it changes.
  const img = el("img", { alt: "" });
  const panel = el("div", { class: "panel" });
  root.append(el("div", { class: "game" }, el("div", { class: "window" }, img), panel));

  const zoomTo = (level) => {
    const [x, y, zoom] = queue[round].game;
    img.style.transformOrigin = `${x}% ${y}%`;
    img.style.transform = `scale(${[1, 1 + (zoom - 1) / 4, 1 + (zoom - 1) / 2, zoom][level]})`;
  };

  const intro = () => {
    queue = shuffled(photos).slice(0, ROUNDS);
    round = 0;
    points = 0;
    img.src = queue[0].image;
    zoomTo(3);
    panel.replaceChildren(
      el("h3", { class: "name" }, "Guess the place"),
      el("p", { class: "quote" },
        "Five close-ups from around old Dubai. Name each one zoomed right in for 3 points. " +
        "Stepping back shows you more, but costs a point."),
      el("div", { class: "actions" }, el("button", { class: "main", onclick: ask }, "Start")));
  };

  const ask = () => {
    const photo = queue[round];
    let worth = 3;
    img.style.transition = "none"; // don't glide across the next photo and give it away
    img.src = photo.image;
    zoomTo(3);
    void img.offsetWidth;
    img.style.transition = "";

    const value = el("span", {}, "Worth 3");
    const back = el("button", {
      onclick: () => {
        worth -= 1;
        zoomTo(worth);
        value.textContent = `Worth ${worth}`;
        back.hidden = worth === 1;
      },
    }, "Step back");
    const wrong = shuffled(places.filter((p) => p.id !== photo.site)).slice(0, 3);
    const right = places.find((p) => p.id === photo.site);
    panel.replaceChildren(
      el("div", { class: "when score" }, el("span", {}, `${round + 1} of ${ROUNDS}`), value),
      el("h3", { class: "name" }, "Where is this?"),
      el("div", { class: "options" }, ...shuffled([right, ...wrong]).map((place) =>
        el("button", { onclick: () => reveal(place, right, worth) }, place.name))),
      el("div", { class: "actions" }, back));
  };

  const reveal = (picked, right, worth) => {
    const correct = picked === right;
    if (correct) points += worth;
    zoomTo(0);
    const last = round === ROUNDS - 1;
    const next = el("button", {
      class: "main",
      onclick: () => { if (last) finish(); else { round += 1; ask(); } },
    }, last ? "See your score" : "Next photo");
    panel.replaceChildren(
      el("div", { class: "when score" },
        el("span", {}, `${round + 1} of ${ROUNDS}`), el("span", {}, `${points} points`)),
      el("h3", { class: "name" }, correct ? `Yes, ${right.name}` : `It's ${right.name}`),
      quotation(queue[round]),
      credit(queue[round]),
      el("div", { class: "actions" }, next,
        el("button", { onclick: () => setTriggerValue("open", right.id) }, "Open dossier")));
    next.focus({ preventScroll: true });
  };

  const finish = () => {
    const best = ROUNDS * 3;
    const verdict = points >= best * 0.8 ? "You know old Dubai well."
      : points >= best * 0.4 ? "A good eye. A drive around them would sharpen it."
        : "Time to go and see them for yourself.";
    panel.replaceChildren(
      el("div", {}, el("span", { class: "total" }, points), ` out of ${best}`),
      el("p", { class: "quote" }, verdict),
      el("div", { class: "actions" },
        el("button", { class: "main", onclick: () => { intro(); ask(); } }, "Play again"),
        el("button", { onclick: () => setTriggerValue("open", "drives") }, "Pick a drive")));
  };

  intro();
}
