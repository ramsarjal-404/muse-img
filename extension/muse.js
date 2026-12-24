import { findImages } from "./page.js";

export const MUSE = "http://127.0.0.1:8765";
const TYPES = /^image\/(jpeg|png|webp|gif|avif|svg\+xml|tiff)/;

export async function token() {
  return (await chrome.storage.local.get("token")).token ?? "";
}

/** Checks that Muse is open and accepts this extension. Returns null when all is well. */
export async function problem() {
  const t = await token();
  if (!t) return "pair";
  try {
    const r = await fetch(`${MUSE}/api/ping`, { headers: { "X-Muse-Token": t } });
    return r.ok ? null : "pair";
  } catch {
    return "closed";
  }
}

export async function look(tabId) {
  const [{ result }] = await chrome.scripting.executeScript({ target: { tabId }, func: findImages });
  return result;
}

/** Reads the image the browser already shows and hands it to Muse. A site that
    refuses the request is left alone: the user is told instead. */
export async function save({ src, title, page, artist = "", license = "" }) {
  let blob;
  try {
    const r = await fetch(src, { credentials: "omit", referrerPolicy: "strict-origin-when-cross-origin" });
    if (!r.ok) throw new Error(`The site answered ${r.status}`);
    blob = await r.blob();
  } catch (e) {
    throw new Error(e instanceof TypeError ? "The site does not allow saving this image" : e.message);
  }
  if (!TYPES.test(blob.type)) throw new Error("The site sent something that is not an image");
  const form = new FormData();
  form.append("file", blob, decodeURIComponent(new URL(src).pathname.split("/").pop() || "image"));
  for (const [k, v] of Object.entries({ page_url: page, image_url: src, title, artist, license })) form.append(k, v ?? "");
  let r;
  try {
    r = await fetch(`${MUSE}/api/capture`, { method: "POST", body: form, headers: { "X-Muse-Token": await token() } });
  } catch {
    throw new Error("Muse is not open");
  }
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(r.status === 403 ? "Muse did not accept the pairing code" : body.error ?? "Muse could not save this image");
  return body; // { new, id, … }
}
