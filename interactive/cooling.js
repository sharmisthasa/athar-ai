// A section through a courtyard house: choose a part to see what it does, by day or night.
const DRAWING = `
<svg viewBox="0 0 900 470" role="img" aria-label="Drawing of a courtyard house cut in half: a lane, two floors of rooms, a courtyard, and a wind tower over a room">
  <defs>
    <pattern id="stone" width="14" height="10" patternUnits="userSpaceOnUse">
      <rect width="14" height="10" fill="var(--coral)"/>
      <path d="M0 0H14M0 5H14M4 0V5M11 5V10" stroke="#A8997F" stroke-width="0.8" fill="none"/>
    </pattern>
    <marker id="tip" viewBox="0 0 8 8" refX="5" refY="4" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 0L7 4L0 8" fill="none" stroke="context-stroke" stroke-width="1.5"/></marker>
  </defs>
  <rect class="sky" width="900" height="420"/>
  <circle class="sun" cx="90" cy="70" r="26"/>
  <path class="moon" d="M96 44a26 26 0 1 0 18 42a22 22 0 0 1-18-42z"/>
  <path class="line" d="M0 420H900"/>
  <path class="room" d="M174 204H392V420H174zM584 234H776V420H584z"/>

  <g data-part="lane">
    <rect x="0" y="230" width="70" height="190" fill="url(#stone)" class="line"/>
    <path class="shade" d="M70 230L150 320V420H70z"/>
    <path class="air" d="M110 250V400"/>
  </g>
  <g data-part="walls">
    <path fill="url(#stone)" class="line" d="M150 200H174V420H150zM376 320H392V420H376zM560 230H584V350H560zM776 230H800V420H776zM150 188H400V204H150zM174 306H400V320H174z"/>
    <path fill="url(#stone)" class="line" d="M552 218H650V234H552zM716 218H808V234H716z"/>
    <g class="heat"><path d="M836 270H806"/><path d="M836 320H806"/><path d="M836 370H806"/></g>
    <g class="warmth"><path d="M796 270H836"/><path d="M796 320H836"/><path d="M796 370H836"/></g>
  </g>
  <g data-part="windows">
    <rect x="146" y="226" width="32" height="22" class="gap"/><rect x="146" y="336" width="32" height="14" class="gap"/>
    <path class="line" d="M150 226V248M156 226V248M162 226V248M168 226V248M174 226V248M150 336V350M156 336V350M162 336V350M168 336V350M174 336V350"/>
  </g>
  <g data-part="court">
    <path class="line" d="M400 204V306M384 204V306M392 260H400M384 260H392"/>
    <path class="line thin" d="M384 262H400M384 272H400M384 282H400M384 292H400"/>
    <path class="line" d="M480 420C478 380 484 350 480 322M480 322C462 306 446 312 438 328M480 322C498 306 514 312 522 328M480 322C470 298 456 292 444 298M480 322C490 298 504 292 516 298M480 322V292"/>
    <path class="air" d="M584 396C540 396 530 360 530 300S520 190 500 150"/>
  </g>
  <g data-part="tower">
    <path fill="url(#stone)" class="line" d="M642 62H724V76H642zM650 148H660V320H650zM706 148H716V320H706z"/>
    <path class="line" d="M650 76V148M664 76V148M683 76V148M702 76V148M716 76V148"/>
    <path class="line" d="M636 100H650M636 124H650M716 100H730M716 124H730M662 148L704 78M662 78L704 148"/>
    <path class="air strong" d="M470 96C560 84 610 104 660 110C682 114 676 150 676 200V330C676 380 640 396 592 396"/>
    <path class="air strong" d="M500 126C580 116 620 122 662 130C692 136 692 170 692 210V330C692 372 720 392 762 392"/>
  </g>
  <g class="figures"><path d="M250 420V388M250 388a7 7 0 1 0-.1 0M241 420L250 396L259 420"/><path d="M110 420V388M110 388a7 7 0 1 0-.1 0M101 420L110 396L119 420"/></g>
</svg>`;

export default function ({ data, parentElement }) {
  const root = parentElement.querySelector(".root");
  if (!firstRun(root)) return;
  const drawing = el("div", { class: "drawing" });
  drawing.innerHTML = DRAWING;

  const rows = data.map((part, n) => el("li", {},
    el("button", { onclick: () => choose(n) }, el("span", { class: "number" }, n + 1), part.title),
    el("div", { class: "note" }, quotation(part))));
  const choose = (n) => {
    rows.forEach((row, i) => row.classList.toggle("open", i === n));
    drawing.dataset.chosen = data[n].part;
    drawing.querySelectorAll("[data-part]").forEach((group) =>
      group.classList.toggle("lit", group.dataset.part === data[n].part));
  };
  data.forEach((part, n) => { drawing.querySelector(`[data-part=${part.part}]`).onclick = () => choose(n); });

  const times = ["Day", "Night"].map((time) => el("button", { onclick: () => setTime(time) }, time));
  const setTime = (time) => {
    drawing.classList.toggle("night", time === "Night");
    times.forEach((button) => button.setAttribute("aria-pressed", button.textContent === time));
  };

  root.append(el("div", { class: "closer" },
    el("div", {},
      drawing,
      el("div", { class: "under" },
        el("div", { class: "pills" }, ...times),
        el("p", { class: "credit" }, "A simplified drawing of a typical house, not a survey of this one."))),
    el("ol", { class: "spots" }, ...rows)));
  setTime("Day");
  choose(0);
}
