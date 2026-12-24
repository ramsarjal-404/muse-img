/* Runs inside a page to describe what is visible. Read-only: it never clicks,
   submits or evaluates anything supplied by the page. Python decides what counts
   as artwork (browser/artwork.py) from the plain data returned here. */
(() => {
  const abs = (u) => { try { return new URL(u, document.baseURI).href } catch { return null } };
  const text = (n, max = 200) => (n?.textContent || '').replace(/\s+/g, ' ').trim().slice(0, max);
  const srcset = (value) => (value || '').split(/,\s+(?=\S)/).map((part) => {
    const [url, size = '1x'] = part.trim().split(/\s+/);
    const n = parseFloat(size) || 1;
    return url ? { url: abs(url), weight: size.endsWith('w') ? n : n * 1000 } : null;
  }).filter((x) => x && x.url);
  const LAZY = ['data-src', 'data-original', 'data-lazy', 'data-lazy-src', 'data-full', 'data-full-src',
    'data-large', 'data-large_image', 'data-hi-res-src', 'data-zoom-image', 'data-image', 'data-orig-file'];
  const CHROME = 'nav,header,footer,aside,[role=navigation],[role=banner],[role=contentinfo],[role=complementary]';

  const images = [];
  const add = (el, urls, extra = {}) => {
    const good = [...new Set(urls.filter((u) => u && /^https?:/.test(u)))];
    if (!good.length) return;
    const r = el.getBoundingClientRect();
    const link = el.closest('a[href]');
    const names = [];
    for (let n = el, i = 0; n && i < 4; n = n.parentElement, i++) {
      names.push(n.id || '', typeof n.className === 'string' ? n.className : '', n.getAttribute('aria-label') || '');
    }
    const fig = el.closest('figure');
    images.push({
      urls: good, alt: el.getAttribute('alt') || el.getAttribute('aria-label') || '',
      caption: fig ? text(fig.querySelector('figcaption')) : '',
      natural_width: el.naturalWidth || 0, natural_height: el.naturalHeight || 0,
      width: Math.round(r.width), height: Math.round(r.height), top: Math.round(r.top + scrollY),
      link: link ? link.href : '', names: names.join(' ').slice(0, 400),
      in_chrome: !!el.closest(CHROME), in_main: !!el.closest('main,article,[role=main]'),
      round: parseFloat(getComputedStyle(el).borderTopLeftRadius) >= Math.min(r.width, r.height) / 2 - 1 && r.width > 0,
      ...extra,
    });
  };

  for (const img of document.images) {
    const sets = [];
    const pic = img.closest('picture');
    if (pic) for (const s of pic.querySelectorAll('source')) sets.push(...srcset(s.srcset || s.dataset.srcset));
    sets.push(...srcset(img.srcset), ...srcset(img.dataset.srcset), ...srcset(img.dataset.lazySrcset));
    sets.sort((a, b) => b.weight - a.weight);
    const lazy = LAZY.map((k) => img.getAttribute(k)).filter(Boolean).map(abs);
    add(img, [...lazy, ...sets.map((s) => s.url), abs(img.currentSrc || img.src)]);
  }
  for (const el of document.querySelectorAll('div,section,a,span,li,figure')) {
    if (images.length > 1500) break;
    const r = el.getBoundingClientRect();
    if (r.width < 240 || r.height < 180) continue;
    const m = /url\(["']?([^"')]+)["']?\)/.exec(getComputedStyle(el).backgroundImage || '');
    if (m) add(el, [abs(m[1])], { background: true });
  }

  const links = [];
  const seen = new Set();
  for (const a of document.querySelectorAll('a[href]')) {
    if (!/^https?:/.test(a.href) || links.length >= 1500) continue;
    const key = a.href + (a.querySelector('img') ? '#i' : '');
    if (seen.has(key)) continue;
    seen.add(key);
    links.push({ url: a.href, text: text(a, 120), rel: a.rel || '', has_image: !!a.querySelector('img,picture'),
      download: a.hasAttribute('download'), in_chrome: !!a.closest(CHROME) });
  }

  const meta = (...names) => {
    for (const n of names) {
      const el = document.querySelector(`meta[property="${n}"],meta[name="${n}"],meta[itemprop="${n}"]`);
      if (el?.content) return el.content.trim().slice(0, 500);
    }
    return '';
  };
  const ld = [];
  for (const s of document.querySelectorAll('script[type="application/ld+json"]')) {
    if (s.textContent.length < 200000 && ld.length < 6) ld.push(s.textContent);
  }
  const lic = document.querySelector('a[rel~=license],link[rel~=license],a[href*="creativecommons.org/licenses/"],a[href*="creativecommons.org/publicdomain/"]');
  const author = document.querySelector('a[rel~=author],[itemprop=author],[itemprop=creator],.author a,.byline a');
  const next = document.querySelector('a[rel~=next],link[rel~=next]');
  return {
    url: location.href, title: document.title || '', heading: text(document.querySelector('h1')),
    og_title: meta('og:title', 'twitter:title'), og_image: abs(meta('og:image:secure_url', 'og:image', 'twitter:image')) || '',
    author: meta('author', 'article:author', 'twitter:creator') || text(author, 120), author_url: author?.href || '',
    license_url: lic?.href || '', license_text: text(lic, 120), next: next?.href || '',
    body_text: (document.body?.innerText || '').slice(0, 1500), json_ld: ld, images, links,
    scroll_height: document.documentElement.scrollHeight,
  };
})()
