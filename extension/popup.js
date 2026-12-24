import { look, problem, save } from "./muse.js";

const $ = (id) => document.getElementById(id);
const status = (t) => ($("status").textContent = t);
const chosen = new Map();
let page;

function count() {
  const n = chosen.size;
  $("save").disabled = !n;
  $("save").textContent = n ? `Save ${n} image${n === 1 ? "" : "s"}` : "Save";
}

function show() {
  document.querySelector("footer").hidden = !page.images.length;
  status(page.images.length ? `${page.images.length} image${page.images.length === 1 ? "" : "s"} on this page` : "No large images on this page");
  $("grid").replaceChildren(...page.images.map((image) => {
    const b = document.createElement("button"), i = document.createElement("img");
    b.type = "button";
    b.title = image.title;
    b.setAttribute("aria-label", image.title);
    b.setAttribute("aria-pressed", "false");
    i.src = image.shown;
    i.alt = "";
    b.append(i);
    b.onclick = () => {
      if (!chosen.delete(image)) chosen.set(image, b);
      b.setAttribute("aria-pressed", String(chosen.has(image)));
      count();
    };
    return b;
  }));
}

async function start() {
  const issue = await problem();
  $("pair").hidden = issue !== "pair";
  if (issue === "closed") return status("Open Muse on this computer, then try again");
  if (issue) return status("");
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  try {
    page = await look(tab.id);
    show();
  } catch {
    status("Muse cannot look at this page");
  }
}

$("pair").onsubmit = async (e) => {
  e.preventDefault();
  await chrome.storage.local.set({ token: $("code").value.trim() });
  $("code").value = "";
  await start();
  if (!$("pair").hidden) status("That code was not accepted");
};
$("all").onclick = () => $("grid").childNodes.forEach((b) => b.getAttribute("aria-pressed") === "false" && b.click());
$("save").onclick = async () => {
  const work = [...chosen];
  const origins = [...new Set(work.map(([i]) => `${new URL(i.src).origin}/*`))];
  if (!(await chrome.permissions.request({ origins }))) return status("Without that permission the images cannot be read");
  $("save").disabled = true;
  let saved = 0, known = 0, problemText = "";
  for (const [image, b] of work) {
    const note = document.createElement("span");
    note.textContent = "Saving";
    b.append(note);
    try {
      const r = await save({ ...image, page: page.page, artist: page.artist, license: page.license });
      note.textContent = r.new ? "Saved" : "Already saved";
      r.new ? saved++ : known++;
    } catch (e) {
      note.textContent = "Not saved";
      b.title = problemText = e.message;
    }
    chosen.delete(image);
    b.setAttribute("aria-pressed", "false");
  }
  count();
  status([saved && `${saved} saved`, known && `${known} already there`, problemText].filter(Boolean).join(". "));
};
start();
