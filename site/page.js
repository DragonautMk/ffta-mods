"use strict";
// Texts come from mods of other people, so they are only ever set as text.
const FORM = "https://github.com/DragonautMk/ffta-mods/issues/new?template=add.yml";
const REMOVE = "https://github.com/DragonautMk/ffta-mods/issues/new?template=remove.yml";
const HIDE_AFTER_DAYS = 7; // A mod that cannot be reached for this long is not shown.
const $ = (id) => document.getElementById(id);
let mods = [], releases = {};

function make(tag, text, name) {
  const element = document.createElement(tag);
  if (text) element.textContent = text;
  if (name) element.className = name;
  return element;
}
const words = (area) => area[0].toUpperCase() + area.slice(1).replaceAll("_", " ");

let timer;
function notice(text) {
  $("notice").textContent = text;
  clearTimeout(timer);
  timer = setTimeout(() => { $("notice").textContent = ""; }, 8000);
}

async function copy(mod) {
  try {
    await navigator.clipboard.writeText(mod.link);
    notice(`Link of ${mod.name} copied. In the game: System > Mods > Add a mod from the copied link.`);
  } catch {
    prompt("Copy this link:", mod.link);
  }
}

function card(mod) {
  const item = make("li");
  item.append(make("h3", mod.name));
  item.append(make("p", `${mod.version}${mod.author ? ` · by ${mod.author}` : ""} · ${mod.updated}`, "quiet"));
  item.append(make("p", mod.description));
  const chips = make("div", "", "chips");
  chips.append(...mod.areas.map((area) => make("span", words(area))));
  item.append(chips);
  const release = releases[mod.api];
  item.append(make("p", release ? `Needs the game ${release} or later` : "Needs a version of the game that is not out yet", "quiet"));
  if (mod.needs.length) item.append(make("p", `Needs: ${mod.needs.join(", ")}`, "quiet"));
  const actions = make("div", "", "actions");
  const button = make("button", "Copy link", "button");
  button.type = "button";
  button.setAttribute("aria-label", `Copy the link of ${mod.name}`);
  button.addEventListener("click", () => copy(mod));
  actions.append(button);
  if (mod.link.startsWith("https://") && !mod.link.includes("/releases/download/")) {
    const more = make("a", "Details");
    more.href = mod.link;
    more.rel = "noopener noreferrer nofollow";
    more.setAttribute("aria-label", `Details of ${mod.name}`);
    actions.append(more);
  }
  const report = make("a", "Report", "quiet");
  report.href = `${REMOVE}&mod=${encodeURIComponent(mod.id)}`;
  report.setAttribute("aria-label", `Report or remove ${mod.name}`);
  actions.append(report);
  item.append(actions);
  return item;
}

function show() {
  const asked = $("search").value.toLowerCase().split(/\s+/).filter(Boolean);
  const area = $("area").value;
  const text = (mod) => [mod.name, mod.author, mod.description, mod.id, ...mod.areas.map(words)].join(" ").toLowerCase();
  const found = mods.filter((mod) => (!area || mod.areas.includes(area)) && asked.every((word) => text(mod).includes(word)));
  const byName = (a, b) => a.name.localeCompare(b.name);
  found.sort($("order").value === "name" ? byName : (a, b) => b.updated.localeCompare(a.updated) || byName(a, b));
  $("mods").replaceChildren(...found.map(card));
  $("count").textContent = mods.length === 0 ? "No mods yet. Yours can be the first." : found.length === 0 ? "No mod fits. Try other words." : found.length === 1 ? "1 mod" : `${found.length} mods`;
}

async function start() {
  try {
    const read = async (name) => (await fetch(name, { cache: "no-cache" })).json();
    const [index, config] = await Promise.all([read("mods.json"), read("config.json")]);
    releases = config.releases;
    const fresh = (mod) => !mod.missing_since || (Date.now() - Date.parse(mod.missing_since)) / 864e5 < HIDE_AFTER_DAYS;
    mods = index.mods.filter(fresh);
    const areas = [...new Set(mods.flatMap((mod) => mod.areas))].sort();
    $("area").append(...areas.map((area) => new Option(words(area), area)));
    show();
  } catch {
    $("count").textContent = "The list could not be loaded. Reload the page.";
  }
}

document.querySelector(".filters").addEventListener("submit", (event) => event.preventDefault());
for (const id of ["search", "area", "order"]) $(id).addEventListener("input", show);
$("send").addEventListener("submit", (event) => {
  event.preventDefault();
  const link = $("link").value.trim();
  location.href = link ? `${FORM}&mod=${encodeURIComponent(link)}` : FORM;
});
start();
