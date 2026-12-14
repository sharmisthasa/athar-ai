// What it's made of: choose a material to see it close up and where it came from.
// The coastline is Natural Earth's (public domain), ten units to a degree from 28°E, 38°N.
const LAND = "M221,516L222,528L224,530L192,530L197,526L200,521L199,517L203,518L208,511L209,505L212,500L215,505L218,509ZM532,318L523,320L519,312L517,298L521,282L528,287L533,294L538,305L536,315ZM66,23L59,28L60,29L60,30L50,34L45,33L43,29L47,29L48,29L49,26L57,26ZM650,181L644,173L641,168L640,163L638,158L634,152L625,152L626,156L623,162L618,160L617,161L614,160L610,159L609,163L602,163L590,165L590,173L585,178L571,185L559,197L552,203L542,210L542,214L537,217L528,220L523,221L520,229L522,242L523,250L519,259L519,276L513,277L509,285L512,288L503,291L499,297L495,300L486,291L481,277L477,267L474,262L469,253L466,240L464,234L455,220L451,201L448,188L448,176L446,166L432,172L425,171L412,159L416,155L413,152L402,143L394,141L391,133L384,126L365,128L349,128L335,129L316,126L305,124L294,123L290,110L285,109L277,110L267,115L255,112L245,104L235,101L229,92L221,79L216,80L209,77L206,81L200,80L202,85L201,87L204,94L208,103L213,105L215,109L222,113L222,117L221,121L222,124L225,127L227,130L228,132L227,125L230,120L233,119L236,122L236,128L234,134L236,138L238,137L238,140L246,138L254,138L260,139L267,132L274,126L281,119L284,116L285,117L284,121L283,123L284,131L288,138L294,141L301,143L307,144L312,150L315,153L318,155L318,157L314,163L313,166L309,169L305,176L300,175L298,178L297,183L298,189L297,191L292,191L286,194L285,199L283,201L277,201L273,204L273,208L268,210L262,210L256,213L251,213L244,216L242,221L242,224L232,228L216,233L207,240L202,241L199,240L194,244L187,246L179,247L176,247L174,250L171,250L170,253L165,253L162,254L155,254L152,248L153,242L151,239L149,232L146,228L148,227L147,223L148,221L148,217L146,212L143,209L143,205L138,202L132,193L129,185L122,178L118,177L111,167L110,160L111,154L105,143L100,139L95,137L92,131L92,129L89,124L86,122L82,114L76,106L71,99L66,99L68,94L68,90L70,86L69,85L66,89L64,97L62,102L59,104L56,100L51,96L44,81L43,82L47,93L53,103L61,119L65,124L68,130L77,141L75,142L75,149L87,158L89,160L92,170L90,172L91,182L95,194L99,196L104,200L110,212L113,221L118,226L132,235L137,241L143,247L146,250L151,253L153,256L153,260L147,263L151,265L155,267L157,271L161,276L166,276L176,273L186,272L195,269L200,268L204,266L209,266L213,266L217,264L223,263L227,260L231,260L231,263L230,268L230,274L228,277L226,288L221,299L215,312L206,327L197,338L186,351L176,360L161,369L151,377L140,389L138,394L136,397L129,401L126,405L123,406L121,413L118,417L116,423L112,427L107,439L108,445L114,448L115,451L112,457L113,460L112,465L115,471L119,481L123,483L125,488L124,498L126,506L126,522L128,527L126,530L-10,530L-10,66L-5,67L5,70L9,71L17,68L21,65L30,64L37,66L40,71L42,67L50,70L58,70L63,68L66,65L65,64L68,59L70,52L71,49L71,49L75,41L80,34L80,34L79,26L81,22L78,17L82,13L76,14L67,12L60,18L45,19L37,14L26,13L24,17L17,19L7,13L-4,13L-10,3L-10,3L-10,-10L650,-10ZM211,-10L209,-8L209,-3L212,4L221,6L228,11L243,13L258,10L259,8L257,1L259,-10L258,-10Z";
const at = (lon, lat) => [(lon - 28) * 10, (38 - lat) * 10];
const DUBAI = at(55.3, 25.27);

function svg(tag, props, text = "") {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(props)) node.setAttribute(name, value);
  node.textContent = text;
  return node;
}

export default function ({ data, parentElement }) {
  const root = parentElement.querySelector(".root");
  if (!firstRun(root)) return;

  const map = svg("svg", { viewBox: "0 0 640 520", role: "img", "aria-label": "Map of the Indian Ocean" });
  const route = svg("g", {});
  map.append(
    svg("path", { d: LAND, class: "land" }), route,
    svg("circle", { cx: DUBAI[0], cy: DUBAI[1], r: 5, class: "dubai" }),
    svg("text", { x: DUBAI[0] + 12, y: DUBAI[1] - 8 }, "Dubai"));
  const words = el("div", { class: "side" });

  const choose = (n) => {
    const material = data[n];
    const origin = material.origin;
    swatches.forEach((swatch, i) => swatch.setAttribute("aria-pressed", i === n));
    route.replaceChildren();
    if (origin) {
      const [x, y] = at(origin.lon, origin.lat);
      if (Math.hypot(x - DUBAI[0], y - DUBAI[1]) < 10) {
        route.append(svg("circle", { cx: DUBAI[0], cy: DUBAI[1], r: 18, class: "local" }));
      } else {
        const bend = [(x + DUBAI[0]) / 2 + 45, (y + DUBAI[1]) / 2 + 20];
        route.append(
          svg("path", { d: `M${x},${y}Q${bend}  ${DUBAI}`, class: "voyage", pathLength: 1 }),
          svg("circle", { cx: x, cy: y, r: 5, class: "origin" }),
          svg("text", { x: x - 12, y: y + 4, "text-anchor": "end" }, origin.place));
      }
    }
    words.replaceChildren(...[
      el("h3", { class: "name" }, material.name),
      quotation(material),
      origin && origin.text !== material.text
        ? el("div", {},
          el("div", { class: "when" }, origin.about || "Where it came from"),
          quotation(origin))
        : null,
      credit(material),
    ].filter(Boolean));
  };

  const swatches = data.map((material, n) => {
    const [x, y, zoom] = material.view;
    const img = el("img", { src: material.image, alt: "", loading: "lazy" });
    img.style.objectPosition = img.style.transformOrigin = `${x}% ${y}%`;
    img.style.setProperty("--zoom", zoom);
    return el("button", { onclick: () => choose(n) },
      el("span", { class: "crop" }, img), el("span", { class: "label" }, material.name));
  });
  root.append(
    el("div", { class: "swatches" }, ...swatches),
    el("div", { class: "origins" }, el("div", { class: "sea" }, map), words));
  // Open on something that came from far away, if this building has it.
  choose(Math.max(0, data.findIndex(({ origin }) => origin && Math.abs(origin.lon - 55.3) > 1)));
}
