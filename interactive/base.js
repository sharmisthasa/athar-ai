// Shared by the interactive pieces in the gallery and the dossiers.
// el("p", {class: "x"}, "text", child) builds an element; text is always escaped.
function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(props)) {
    if (name.startsWith("on")) node[name] = value;
    else if (value !== null && value !== undefined) node.setAttribute(name, value);
  }
  node.append(...children.filter((child) => child !== null && child !== undefined));
  return node;
}

function link(text, url) {
  return el("a", { href: url, target: "_blank", rel: "noopener noreferrer" }, text);
}

// The source's own words, then who said them.
function quotation(item) {
  return el("p", { class: "quote" }, `“${item.text}” `, link(item.publisher, item.url));
}

function credit(photo) {
  return el("p", { class: "credit" },
    "Photograph: ", link(photo.artist, photo.page), `, ${photo.license}`);
}

// Streamlit calls the component again on every rerun; only build it the first time.
function firstRun(root) {
  if (root.dataset.ready) return false;
  root.dataset.ready = "yes";
  return true;
}
