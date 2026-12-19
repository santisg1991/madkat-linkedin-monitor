"""Monitor diario de publicaciones de LinkedIn para Madkat Labs.

Abre las busquedas de LinkedIn configuradas en searches.json con la
sesion del dueno (cookie li_at), lee las publicaciones y guarda las nuevas en
data/linkedin.json. El agente comercial de Claude las pasa a la hoja y las clasifica.

Solo lee: no da me gusta, no comenta, no envia mensajes ni conecta.
"""

import json
import os
import random
import re
import sys
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path

from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

ROOT = Path(__file__).resolve().parent
SEARCHES_FILE = ROOT / "searches.json"
DATA_FILE = ROOT / "data" / "linkedin.json"
STATUS_FILE = ROOT / "data" / "status.json"
MAX_SEARCHES = int(os.environ.get("MAX_SEARCHES", "12"))
SCROLLS = int(os.environ.get("SCROLLS", "4"))
KEEP_DAYS = 60
DEBUG_DIR = ROOT / "debug"
LIMA = timezone(timedelta(hours=-5))

# Extrae publicaciones del DOM de resultados. LinkedIn cambia sus clases a menudo,
# asi que se prueban varias rutas y al final se usa el URN de la actividad.
EXTRACT_JS = r"""
() => {
  const out = [];
  const seen = new Set();
  const pick = (root, sels) => {
    for (const s of sels) { const e = root.querySelector(s); if (e && e.innerText.trim()) return e.innerText.trim(); }
    return '';
  };
  let cards = Array.from(document.querySelectorAll('[data-urn^="urn:li:activity"], [data-id^="urn:li:activity"], [data-chameleon-result-urn^="urn:li:activity"]'));
  if (!cards.length) {
    // Respaldo: enlaces a /feed/update/urn:li:activity:... y su contenedor mas cercano con texto largo.
    const links = Array.from(document.querySelectorAll('a[href*="urn:li:activity:"]'));
    cards = links.map(a => {
      let el = a;
      for (let i = 0; i < 12 && el.parentElement; i++) { el = el.parentElement; if (el.innerText && el.innerText.length > 200 && el.tagName !== 'MAIN') break; }
      el.dataset.mkUrn = (a.href.match(/urn:li:activity:\d+/) || [''])[0];
      return el;
    });
  }
  for (const c of cards) {
    const urn = c.getAttribute('data-urn') || c.getAttribute('data-id') || c.getAttribute('data-chameleon-result-urn') || c.dataset.mkUrn || '';
    const m = urn.match(/urn:li:activity:\d+/);
    if (!m || seen.has(m[0])) continue;
    seen.add(m[0]);
    const text = pick(c, ['.update-components-text', '.feed-shared-inline-show-more-text', '.feed-shared-update-v2__description', '[data-test-id="main-feed-activity-card__commentary"]']) || c.innerText.trim();
    out.push({
      urn: m[0],
      author: pick(c, ['.update-components-actor__title span[aria-hidden="true"]', '.update-components-actor__title', '.update-components-actor__name', '.feed-shared-actor__name']).split('\n')[0],
      subtitle: pick(c, ['.update-components-actor__description span[aria-hidden="true"]', '.update-components-actor__description', '.feed-shared-actor__description']).split('\n')[0],
      age: pick(c, ['.update-components-actor__sub-description span[aria-hidden="true"]', '.update-components-actor__sub-description', '.feed-shared-actor__sub-description']).split('•')[0].trim(),
      text: text.slice(0, 4000)
    });
  }
  return out;
}
"""


def log(msg):
    print(f"[{datetime.now(LIMA):%H:%M:%S}] {msg}", flush=True)


def read_config():
    cfg = json.loads(SEARCHES_FILE.read_text(encoding="utf-8"))
    searches = [(x["palabra_clave"], x["enlace"]) for x in cfg.get("busquedas", [])
                if x.get("activa", True) and str(x.get("enlace", "")).startswith("https://www.linkedin.com/")]
    exclusions = [w.strip().lower() for w in cfg.get("exclusiones", []) if w.strip()]
    return searches[:MAX_SEARCHES], exclusions


def load_posts():
    if DATA_FILE.exists():
        return json.loads(DATA_FILE.read_text(encoding="utf-8"))
    return []


def save(posts, status):
    DATA_FILE.parent.mkdir(exist_ok=True)
    DATA_FILE.write_text(json.dumps(posts, ensure_ascii=False, indent=1), encoding="utf-8")
    STATUS_FILE.write_text(json.dumps(status, ensure_ascii=False, indent=1), encoding="utf-8")


def is_blocked(page):
    u = page.url
    return any(k in u for k in ("/login", "/checkpoint", "/authwall", "/uas/"))


def scrape(searches):
    li_at = os.environ["LINKEDIN_LI_AT"].strip().strip('"').strip()
    DEBUG_DIR.mkdir(exist_ok=True)
    results, done, errors = [], 0, 0
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--disable-blink-features=AutomationControlled"])
        ctx = browser.new_context(
            locale="es-PE", timezone_id="America/Lima", viewport={"width": 1366, "height": 900},
            user_agent=os.environ.get("USER_AGENT",
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"))
        page = ctx.new_page()
        # Primero una visita sin sesión para que LinkedIn entregue sus cookies base (bcookie, JSESSIONID);
        # sin ellas, li_at sola puede provocar un bucle de redirecciones.
        try:
            page.goto("https://www.linkedin.com/", wait_until="domcontentloaded", timeout=60000)
        except Exception as e:
            log(f"Visita inicial: {str(e).splitlines()[0][:120]}")
        time.sleep(random.uniform(2, 4))
        ctx.add_cookies([{"name": "li_at", "value": li_at, "domain": ".www.linkedin.com", "path": "/",
                          "httpOnly": True, "secure": True, "sameSite": "None"}])
        log(f"Cookies base: {sorted(c['name'] for c in ctx.cookies())} · largo de li_at: {len(li_at)}")
        try:
            page.goto("https://www.linkedin.com/feed/", wait_until="domcontentloaded", timeout=60000)
        except Exception as e:
            raise RuntimeError("LinkedIn no acepta la sesión (bucle de redirecciones al abrir el feed): la cookie li_at no es válida o LinkedIn cerró esa sesión. Copia de nuevo li_at desde Chrome y actualiza el secreto LINKEDIN_LI_AT.") from e
        time.sleep(random.uniform(3, 6))
        logged = page.locator("#global-nav, .global-nav, [data-test-global-nav]").count() > 0
        log(f"Feed: url={page.url.split('?')[0]} titulo={page.title()!r} sesion={'sí' if logged else 'no'} cookies={sorted(c['name'] for c in ctx.cookies())}")
        if is_blocked(page) or not logged:
            page.screenshot(path=str(DEBUG_DIR / "login.png"))
            raise RuntimeError("LinkedIn no reconoce la sesión: la cookie li_at no es válida, venció o LinkedIn la cerró al usarse desde otro lugar. Copia de nuevo li_at y actualiza el secreto LINKEDIN_LI_AT.")
        for i, (kw, url) in enumerate(searches):
            log(f"Búsqueda {i + 1}/{len(searches)}: {kw}")
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=60000)
            except Exception as e:
                errors += 1
                log(f"  no cargó ({str(e).splitlines()[0][:120]}), sigo con la siguiente")
                continue
            if is_blocked(page):
                page.screenshot(path=str(DEBUG_DIR / f"bloqueo-{i}.png"))
                raise RuntimeError("LinkedIn mostró una verificación a mitad de la ejecución; me detuve.")
            time.sleep(random.uniform(4, 7))
            for _ in range(SCROLLS):
                page.mouse.wheel(0, random.randint(1400, 2200))
                time.sleep(random.uniform(2, 4))
            # Expande los "...ver más" visibles para leer el texto completo (no publica nada).
            for b in page.locator("button.feed-shared-inline-show-more-text__see-more-less-toggle, "
                                  "button[aria-label*='ver más' i], button[aria-label*='see more' i]").all()[:15]:
                try:
                    b.click(timeout=1000)
                except Exception:
                    pass
            posts = page.evaluate(EXTRACT_JS)
            log(f"  {len(posts)} publicaciones leídas")
            if not posts:
                page.screenshot(path=str(DEBUG_DIR / f"vacio-{i}.png"), full_page=True)
                (DEBUG_DIR / f"vacio-{i}.html").write_text(page.content(), encoding="utf-8")
            for post in posts:
                post["search"] = kw
            results.extend(posts)
            done += 1
            time.sleep(random.uniform(6, 12))
        browser.close()
    if errors and not done:
        raise RuntimeError(f"Ninguna búsqueda cargó ({errors} errores); la sesión de LinkedIn probablemente no es válida.")
    return results, done


def excluded(text, exclusions):
    t = (text or "").lower()
    return any(re.search(r"(?<!\w)" + re.escape(w) + r"(?!\w)", t) for w in exclusions)


def main():
    searches, exclusions = read_config()
    posts = load_posts()
    now = datetime.now(LIMA)
    cutoff = (now - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
    posts = [p for p in posts if p.get("fecha", "") >= cutoff]
    known = {p["urn"] for p in posts}
    status = {"fecha": now.strftime("%Y-%m-%d %H:%M"), "ok": True, "mensaje": "", "busquedas": 0,
              "nuevas": 0, "descartadas_o_repetidas": 0}
    if not searches:
        status.update(ok=False, mensaje="No hay búsquedas activas en searches.json.")
        save(posts, status)
        return 0
    try:
        found, done = scrape(searches)
    except Exception as e:
        log(f"ERROR: {e}")
        status.update(ok=False, mensaje=str(e))
        save(posts, status)
        return 1
    new, skipped = 0, 0
    for p in found:
        if p["urn"] in known or excluded(p["text"], exclusions):
            skipped += 1
            continue
        known.add(p["urn"])
        new += 1
        posts.append({"fecha": now.strftime("%Y-%m-%d"), "busqueda": p["search"], "urn": p["urn"],
                      "enlace": f"https://www.linkedin.com/feed/update/{p['urn']}/", "autor": p["author"],
                      "subtitulo": p["subtitle"], "antiguedad": p["age"],
                      "texto": re.sub(r"\n{3,}", "\n\n", p["text"])})
    status.update(busquedas=done, nuevas=new, descartadas_o_repetidas=skipped)
    save(posts, status)
    log(f"Nuevas: {new} · descartadas o repetidas: {skipped}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
