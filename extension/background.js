import { look, problem, save } from "./muse.js";

chrome.runtime.onInstalled.addListener(() => {
  chrome.contextMenus.create({ id: "save", title: "Save image to Muse", contexts: ["image"], documentUrlPatterns: ["http://*/*", "https://*/*"] });
});

const badge = async (tabId, text, color, title) => {
  await chrome.action.setBadgeBackgroundColor({ tabId, color });
  await chrome.action.setBadgeText({ tabId, text });
  await chrome.action.setTitle({ tabId, title });
  setTimeout(() => chrome.action.setBadgeText({ tabId, text: "" }).catch(() => {}), 6000);
};

chrome.contextMenus.onClicked.addListener(async (info, tab) => {
  // Must run directly in the click: the browser only asks for site access then.
  const origin = new URL(info.srcUrl).origin;
  const allowed = await chrome.permissions.request({ origins: [`${origin}/*`] }).catch(() => false);
  try {
    if (!allowed) throw new Error("Muse needs your permission to read images from this site");
    const issue = await problem();
    if (issue) throw new Error(issue === "pair" ? "Click the Muse icon and enter the pairing code first" : "Open Muse on this computer first");
    const page = await look(tab.id).catch(() => null);
    const hit = page?.images.find((i) => i.shown === info.srcUrl || i.src === info.srcUrl);
    const saved = await save({ src: hit?.src.startsWith(origin) ? hit.src : info.srcUrl, title: hit?.title || tab.title, page: info.pageUrl, artist: page?.artist, license: page?.license });
    await badge(tab.id, "✓", "#3f6b3a", saved.new ? "Saved to Muse" : "Already in your library");
  } catch (e) {
    await badge(tab.id, "!", "#d62f1a", e.message);
  }
});
