/* These functions run inside the page the user is looking at, once, after a click.
   They only read what is visible to the user. */

/** The images on the page large enough to be worth keeping, biggest first. */
export function findImages() {
  const web = (u) => { try { const x = new URL(u, location.href); return /^https?:$/.test(x.protocol) ? x.href : null; } catch { return null; } };
  const largest = (img) => {
    const sets = [img.srcset, ...[...(img.closest("picture")?.querySelectorAll("source") ?? [])].map((s) => s.srcset)].filter(Boolean).join(", ");
    let best = [img.currentSrc || img.src, img.naturalWidth];
    for (const m of sets.matchAll(/(\S+)\s+([\d.]+)(w|x)(?:,|$)/g)) {
      const width = m[3] === "w" ? Number(m[2]) : Number(m[2]) * img.naturalWidth;
      if (width > best[1]) best = [m[1], width];
    }
    return web(best[0]);
  };
  const seen = new Set(), out = [];
  for (const img of document.images) {
    if (img.naturalWidth < 300 || img.naturalHeight < 220 || img.closest("header, nav, footer, [role=banner], [role=navigation]")) continue;
    const src = largest(img);
    if (!src || seen.has(src)) continue;
    seen.add(src);
    const caption = img.closest("figure")?.querySelector("figcaption")?.innerText ?? "";
    out.push({ src, shown: web(img.currentSrc || img.src), title: (img.alt || caption || document.title).trim().slice(0, 200), width: img.naturalWidth, height: img.naturalHeight });
  }
  const meta = (n) => document.querySelector(`meta[name="${n}"], meta[property="${n}"]`)?.content?.trim() ?? "";
  const licence = document.querySelector('a[rel~="license"], link[rel~="license"]')?.href ?? "";
  return { page: location.href, title: document.title, artist: meta("author") || meta("article:author"), license: web(licence) ?? "", images: out.sort((a, b) => b.width * b.height - a.width * a.height).slice(0, 120) };
}
