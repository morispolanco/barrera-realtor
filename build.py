#!/usr/bin/env python3
"""Genera el sitio estático de mariabarrera.info a partir de los datos del panel de Hercules.

Los datos viven en una base Convex (la misma que usa la app de Hercules donde María
edita las propiedades). La función pública `properties:listPublic` se puede consultar
por HTTPS sin SDK ni credenciales, así que este script no depende de Hercules para leer.

Uso:
    python3 build.py            # regenera public/
    python3 build.py --check    # genera en un directorio temporal y avisa si algo cambiaría

Variables de entorno (opcionales):
    CONVEX_URL    URL de la base; por defecto la de config.json
"""

from __future__ import annotations

import argparse
import hashlib
import html
import io
import json
import os
import re
import shutil
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path

try:
    from PIL import Image
except ImportError:  # pragma: no cover
    Image = None

ROOT = Path(__file__).resolve().parent
CONFIG = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
TEMPLATES = ROOT / "templates"
PUBLIC = ROOT / "public"
STATE_FILE = ROOT / "state.json"

DOMAIN = CONFIG["domain"].rstrip("/")
CONVEX_URL = (os.environ.get("CONVEX_URL") or CONFIG["convex_url"]).rstrip("/")
CONVEX_QUERY = CONFIG["convex_query"]
AGENT = CONFIG["agent"]
ZONES = CONFIG["zone_labels"]
LABELS = CONFIG["labels"]
UA = "mariabarrera.info-bot/1.0 (+https://mariabarrera.info)"

from svgs import ICONS  # noqa: E402  (iconos idénticos a los del sitio publicado)

STATUS_ORDER = {"available": 0, "pending": 1, "closed": 2}


# --------------------------------------------------------------------------- #
# utilidades
# --------------------------------------------------------------------------- #

def esc(value) -> str:
    return html.escape(str(value), quote=True)


def money(cents) -> str:
    if cents is None:
        return ""
    return "${:,.0f}".format(float(cents) / 100.0)


def number(value) -> str:
    if value is None:
        return ""
    return "{:,.0f}".format(float(value))


def plain(value) -> str:
    """Número sin separador de miles (años, recámaras, baños)."""
    if value is None:
        return ""
    return "{:.0f}".format(float(value))


def quote(value: str) -> str:
    return urllib.parse.quote(value, safe="")


def truncate(text: str, limit: int = 157) -> str:
    """Corta en la última palabra antes del límite, como en el sitio publicado."""
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip() + "…"


def http_get(url: str, timeout: int = 60) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def convex_query(path: str, args: dict | None = None, attempts: int = 3) -> list:
    body = json.dumps({"path": path, "args": args or {}, "format": "json"}).encode("utf-8")
    last_error = None
    for attempt in range(1, attempts + 1):
        try:
            request = urllib.request.Request(
                f"{CONVEX_URL}/api/query",
                data=body,
                headers={"Content-Type": "application/json", "User-Agent": UA},
            )
            with urllib.request.urlopen(request, timeout=60) as response:
                payload = json.loads(response.read().decode("utf-8"))
            if payload.get("status") != "success":
                raise RuntimeError(f"Convex respondió con error: {payload.get('errorMessage')}")
            return payload["value"]
        except Exception as error:  # noqa: BLE001 - se reintenta cualquier fallo de red
            last_error = error
            if attempt < attempts:
                time.sleep(2 * attempt)
    raise RuntimeError(f"No se pudo leer {path} en {CONVEX_URL}: {last_error}")


# --------------------------------------------------------------------------- #
# datos
# --------------------------------------------------------------------------- #

def normalize(raw: dict) -> dict:
    def first(*values):
        for value in values:
            if value not in (None, "", []):
                return value
        return None

    address = (raw.get("address") or "").strip()
    return {
        "slug": (raw.get("slug") or "").strip(),
        "title": (raw.get("title") or "").strip(),
        "title_en": (raw.get("titleEn") or raw.get("title") or "").strip(),
        "description": (raw.get("description") or "").strip(),
        "description_en": (raw.get("descriptionEn") or raw.get("description") or "").strip(),
        "images": [u for u in (raw.get("images") or []) if u],
        "address": address,
        "price_cents": raw.get("priceCents"),
        "bedrooms": raw.get("bedrooms"),
        "bathrooms": raw.get("bathrooms"),
        "sqft": raw.get("sqft"),
        "parking": raw.get("parking"),
        "year": raw.get("yearBuilt"),
        "zone": (raw.get("zone") or "").strip(),
        "status": (raw.get("status") or "available").strip(),
        "operation": (raw.get("operation") or "sale").strip(),
        "type": (raw.get("propertyType") or "house").strip(),
        "features": [f for f in (raw.get("features") or []) if f],
        "hash": "",
    }


def load_properties() -> list[dict]:
    raw = convex_query(CONVEX_QUERY)
    if not isinstance(raw, list):
        raise RuntimeError("La consulta no devolvió una lista de propiedades")

    excluded = set(CONFIG.get("exclude_slugs") or [])
    properties = []
    for item in raw:
        prop = normalize(item)
        if not prop["slug"] or prop["slug"] in excluded:
            continue
        if CONFIG.get("require_images", True) and not prop["images"]:
            # Sin fotos no hay ficha: son registros de prueba o borradores a medio llenar.
            print(f"  · se omite «{prop['title'] or prop['slug']}»: no tiene fotos")
            continue
        prop["hash"] = property_hash(prop)
        properties.append(prop)

    properties.sort(key=lambda p: (
        STATUS_ORDER.get(p["status"], 3),
        -(float(p["price_cents"] or 0)),
        p["title"],
    ))
    return properties


def property_hash(prop: dict) -> str:
    relevant = {k: v for k, v in prop.items() if k not in {"hash"}}
    payload = json.dumps(relevant, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


# --------------------------------------------------------------------------- #
# estado (fechas de publicación y de última modificación)
# --------------------------------------------------------------------------- #

def load_state() -> dict:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    return {"properties": {}, "pages": {}}


def update_state(state: dict, properties: list[dict]) -> dict:
    today = date.today().isoformat()
    known = state.setdefault("properties", {})
    seen = set()
    for prop in properties:
        entry = known.get(prop["slug"])
        if entry is None:
            entry = {"first_seen": today, "lastmod": today, "hash": prop["hash"]}
            known[prop["slug"]] = entry
        elif entry.get("hash") != prop["hash"]:
            entry["hash"] = prop["hash"]
            entry["lastmod"] = today
        seen.add(prop["slug"])
    for slug in list(known):
        if slug not in seen:
            del known[slug]

    pages = state.setdefault("pages", {})
    fingerprint = hashlib.sha256(
        "|".join(sorted(f"{p['slug']}:{p['hash']}" for p in properties)).encode("utf-8")
    ).hexdigest()[:16]
    home = pages.setdefault("home", {"first_seen": today, "lastmod": today, "hash": fingerprint})
    if home.get("hash") != fingerprint:
        home["hash"] = fingerprint
        home["lastmod"] = today
    return state


# --------------------------------------------------------------------------- #
# fotos
# --------------------------------------------------------------------------- #

def save_jpeg(image, destination: Path, max_width: int, quality: int = 82) -> None:
    if image.mode not in ("RGB", "L"):
        image = image.convert("RGB")
    if image.width > max_width:
        height = round(image.height * max_width / image.width)
        image = image.resize((max_width, height), Image.LANCZOS)
    destination.parent.mkdir(parents=True, exist_ok=True)
    image.save(destination, "JPEG", quality=quality, optimize=True, progressive=True)


def sync_images(prop: dict, images_dir: Path, refresh: bool = False) -> dict:
    """Descarga las fotos de la propiedad y las deja en tamaños de tarjeta y ficha."""
    folder = images_dir / prop["slug"]
    manifest_path = folder / "_source.json"
    urls = prop["images"]
    manifest = {}
    if manifest_path.exists():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except ValueError:
            manifest = {}

    multi = len(urls) > 1
    expected = []
    if multi:
        for index in range(1, len(urls) + 1):
            expected += [f"{index:02d}-1600.jpg", f"{index:02d}-800.jpg"]
        expected += ["cover-1600.jpg", "cover-800.jpg"]
    else:
        expected = ["cover.jpg"]

    files_ok = all((folder / name).exists() for name in expected)
    unchanged = manifest.get("images") == urls and files_ok and not refresh
    if unchanged:
        return {"folder": folder, "multi": multi, "count": len(urls)}

    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True, exist_ok=True)

    for index, url in enumerate(urls, start=1):
        data = http_get(url)
        if not multi:
            (folder / "cover.jpg").write_bytes(data)
            break
        if Image is None:
            raise RuntimeError("Falta Pillow: no se pueden redimensionar las fotos")
        image = Image.open(io.BytesIO(data))
        save_jpeg(image, folder / f"{index:02d}-1600.jpg", 1600)
        save_jpeg(image, folder / f"{index:02d}-800.jpg", 800)
        if index == 1:
            shutil.copyfile(folder / "01-1600.jpg", folder / "cover-1600.jpg")
            shutil.copyfile(folder / "01-800.jpg", folder / "cover-800.jpg")
        print(f"    foto {index}/{len(urls)}")

    manifest_path.write_text(json.dumps({"images": urls}, indent=2) + "\n", encoding="utf-8")
    return {"folder": folder, "multi": multi, "count": len(urls)}


def image_paths(prop: dict, assets: dict) -> dict:
    base = f"/assets/img/propiedades/{prop['slug']}"
    if assets["multi"]:
        return {
            "cover_src": f"{base}/cover-800.jpg",
            "cover_srcset": f"{base}/cover-1600.jpg 1600w, {base}/cover-800.jpg 800w",
            "hero": f"{base}/01-1600.jpg",
            "gallery": [(f"{base}/{i:02d}-1600.jpg", f"{base}/{i:02d}-800.jpg") for i in range(1, assets["count"] + 1)],
        }
    return {
        "cover_src": f"{base}/cover.jpg",
        "cover_srcset": None,
        "hero": f"{base}/cover.jpg",
        "gallery": [(f"{base}/cover.jpg", f"{base}/cover.jpg")],
    }


# --------------------------------------------------------------------------- #
# fragmentos HTML
# --------------------------------------------------------------------------- #

def url_for(prop: dict, lang: str) -> str:
    return f"{LABELS[lang]['url_prefix']}{prop['slug']}/"


def title_for(prop: dict, lang: str) -> str:
    return prop["title_en"] if lang == "en" else prop["title"]


def description_for(prop: dict, lang: str) -> str:
    return prop["description_en"] if lang == "en" else prop["description"]


def zone_label(prop: dict, lang: str) -> str:
    return ZONES[lang].get(prop["zone"], prop["zone"].replace("_", " ").title())


def card(prop: dict, lang: str, assets: dict) -> str:
    labels = LABELS[lang]
    paths = image_paths(prop, assets)
    closed = ' class="is-closed"' if prop["status"] == "closed" else ""
    srcset = ""
    if paths["cover_srcset"]:
        srcset = (
            f' srcset="{paths["cover_srcset"]}"'
            ' sizes="(min-width: 1024px) 30vw, (min-width: 640px) 45vw, 92vw"'
        )
    return (
        f'<article class="card" data-op="{esc(prop["operation"])}" '
        f'data-zone="{esc(prop["zone"])}" data-beds="{number(prop["bedrooms"]) or 0}">\n'
        '  <div class="card-media">\n'
        f'    <a href="{url_for(prop, lang)}" tabindex="-1" aria-hidden="true">\n'
        f'      <img src="{paths["cover_src"]}"{srcset} alt="" loading="lazy" decoding="async"{closed}>\n'
        "    </a>\n"
        '    <div class="card-badges">\n'
        f'      <span class="badge badge-op">{esc(labels["operation"].get(prop["operation"], prop["operation"]))}</span>\n'
        f'      <span class="badge badge-{esc(prop["status"])}">'
        f'{esc(labels["status"].get(prop["status"], prop["status"]))}</span>\n'
        "    </div>\n"
        "  </div>\n"
        '  <div class="card-body">\n'
        f'    <p class="card-price">{money(prop["price_cents"])}</p>\n'
        f'    <h3 class="card-title"><a href="{url_for(prop, lang)}">{esc(title_for(prop, lang))}</a></h3>\n'
        f'    <p class="card-address">{ICONS["PIN"]}<span>{esc(prop["address"])}</span></p>\n'
        '    <ul class="card-facts">\n'
        f'      <li>{ICONS["BED"]}{number(prop["bedrooms"])} {esc(labels["beds_card"])}</li>\n'
        f'      <li>{ICONS["BATH"]}{number(prop["bathrooms"])} {esc(labels["baths_card"])}</li>\n'
        f'      <li>{ICONS["RULER"]}{number(prop["sqft"])} sq ft</li>\n'
        "    </ul>\n"
        "  </div>\n"
        "</article>"
    )


def split_address(address: str, prop: dict, lang: str) -> dict:
    parts = [part.strip() for part in address.split(",") if part.strip()]
    street = parts[0] if parts else address
    city = parts[1] if len(parts) > 1 else zone_label(prop, lang)
    region = "CA"
    if len(parts) > 2:
        tail = parts[2].split()
        if tail:
            region = tail[0]
    return {"street": street, "city": city, "region": region}


def head(lang: str, title: str, description: str, canonical: str, es_url: str, en_url: str,
         og_image: str, jsonld: dict | None) -> str:
    desc = esc(truncate(description))
    full_title = esc(f"{title} | Maria A. Barrera")
    ld = ""
    if jsonld is not None:
        ld = ('<script type="application/ld+json">'
              + json.dumps(jsonld, ensure_ascii=False)
              + "</script>")
    locale = "es_US" if lang == "es" else "en_US"
    return f"""<!doctype html>
<html lang="{lang}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{full_title}</title>
<meta name="description" content="{desc}">

<link rel="canonical" href="{canonical}">
<link rel="alternate" hreflang="es" href="{es_url}">
<link rel="alternate" hreflang="en" href="{en_url}">
<link rel="alternate" hreflang="x-default" href="{es_url}">
<meta property="og:type" content="website">
<meta property="og:site_name" content="{esc(CONFIG['site_name'])}">
<meta property="og:title" content="{full_title}">
<meta property="og:description" content="{desc}">
<meta property="og:url" content="{canonical}">
<meta property="og:locale" content="{locale}">
<meta property="og:image" content="{og_image}">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:image" content="{og_image}">

<link rel="icon" href="/assets/img/favicon.ico" sizes="any">
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin><link href="https://fonts.googleapis.com/css2?family=Inter:wght@300..700&family=Playfair+Display:ital,wght@0,400..800;1,400..800&display=swap" rel="stylesheet">
<link rel="stylesheet" href="/assets/css/styles.css">
{ld}
</head>
"""


def chrome(lang: str) -> tuple[str, str]:
    """Cabecera y pie, tomados de la plantilla de la portada para que no se dupliquen."""
    template = (TEMPLATES / f"index.{lang}.html").read_text(encoding="utf-8")
    top = template[template.index('<a class="skip-link"'):template.index("<main")]
    bottom = template[template.index('<footer class="site-footer">'):template.index("</body>")]
    year = str(date.today().year)
    return top.replace("{{YEAR}}", year), bottom.replace("{{YEAR}}", year)


def swap_language_link(top: str, lang: str, target: str) -> str:
    if lang == "es":
        return top.replace('<a href="/en/" hreflang="en" lang="en">EN</a>',
                           f'<a href="{target}" hreflang="en" lang="en">EN</a>')
    return top.replace('<a href="/" hreflang="es" lang="es">ES</a>',
                       f'<a href="{target}" hreflang="es" lang="es">ES</a>')


def property_page(prop: dict, lang: str, assets: dict, state: dict) -> str:
    labels = LABELS[lang]
    paths = image_paths(prop, assets)
    title = title_for(prop, lang)
    description = description_for(prop, lang)
    es_url = f"{DOMAIN}{url_for(prop, 'es')}"
    en_url = f"{DOMAIN}{url_for(prop, 'en')}"
    canonical = es_url if lang == "es" else en_url
    other = url_for(prop, "en" if lang == "es" else "es")
    og_image = f"{DOMAIN}{paths['hero']}"
    entry = state["properties"].get(prop["slug"], {})
    address = split_address(prop["address"], prop, lang)

    jsonld = {
        "@context": "https://schema.org",
        "@type": "RealEstateListing",
        "name": title,
        "url": canonical,
        "description": description[:400],
        "image": og_image,
        "datePosted": entry.get("first_seen") or date.today().isoformat(),
        "address": {
            "@type": "PostalAddress",
            "streetAddress": address["street"],
            "addressLocality": address["city"],
            "addressRegion": address["region"],
            "addressCountry": "US",
        },
        "offers": {
            "@type": "Offer",
            "price": int(round(float(prop["price_cents"] or 0) / 100)),
            "priceCurrency": "USD",
        },
    }

    top, bottom = chrome(lang)
    top = swap_language_link(top, lang, other)

    wa_text = labels["wa_text"].format(title=title)
    wa_url = f"https://wa.me/{AGENT['whatsapp']}?text={quote(wa_text)}"
    mail_url = (f"mailto:{AGENT['email']}?subject={quote(labels['mail_subject'].format(title=title))}"
                f"&body={quote(labels['mail_body'].format(title=title))}")

    facts = [
        (ICONS["HOME"], labels["facts"]["type"], labels["property_type"].get(prop["type"], prop["type"])),
        (ICONS["BED"], labels["facts"]["bedrooms"], plain(prop["bedrooms"])),
        (ICONS["BATH"], labels["facts"]["bathrooms"], plain(prop["bathrooms"])),
        (ICONS["RULER"], labels["facts"]["sqft"], number(prop["sqft"])),
        (ICONS["CAR"], labels["facts"]["parking"], plain(prop["parking"])),
    ]
    if prop["year"]:
        facts.append((ICONS["CALENDAR"], labels["facts"]["year"], plain(prop["year"])))
    facts_html = "".join(
        f'<div class="fact">{icon}<div><span class="fact-label">{esc(label)}</span>'
        f'<span class="fact-value">{esc(value)}</span></div></div>'
        for icon, label, value in facts
    )

    gallery = paths["gallery"]
    if assets["multi"]:
        gallery_main = (
            f'<figure class="gallery-main">\n'
            f'            <img id="gallery-main" src="{gallery[0][0]}" alt="{esc(title)}" fetchpriority="high">\n'
            f'            <figcaption class="gallery-count" id="gallery-count">1 / {len(gallery)}</figcaption>\n'
            "          </figure>\n"
            '          <div class="gallery-thumbs" id="gallery-thumbs">'
            + "".join(
                f'<a href="{full}" data-src="{full}" data-index="{index}" '
                f'class="{"is-active" if index == 0 else ""}" '
                f'aria-label="{esc(labels["gallery_alt_index"].format(title=title, n=index + 1))}">'
                f'<img src="{thumb}" alt="" loading="lazy" decoding="async"></a>'
                for index, (full, thumb) in enumerate(gallery)
            )
            + "</div>"
        )
    else:
        gallery_main = (
            f'<figure class="gallery-main is-small">\n'
            f'            <img id="gallery-main" src="{gallery[0][0]}" alt="{esc(title)}" fetchpriority="high">\n'
            f'            <figcaption class="gallery-count" id="gallery-count">1 / 1</figcaption>\n'
            "          </figure>\n"
            "          "
        )

    features_html = ""
    if prop["features"]:
        items = "".join(f"<li>{ICONS['CHECK']}{esc(feature)}</li>" for feature in prop["features"])
        features_html = (f'        <div class="panel"><h2>{esc(labels["features_heading"])}</h2>'
                         f'<ul class="features">{items}</ul></div>\n')

    description_html = ""
    if description:
        description_html = (
            '        <div class="panel">\n'
            f'          <h2>{esc(labels["description_heading"])}</h2>\n'
            f'          <p class="panel-text">{esc(description)}</p>\n'
            "        </div>\n"
        )

    return (
        head(lang, title, description, canonical, es_url, en_url, og_image, jsonld)
        + f'<body class="has-mobile-bar">\n'
        + top
        + f"""<main id="main" class="page-top prop-main">
  <div class="container prop-wrap">
    <a class="back-link" href="{labels['back_href']}">{ICONS['ARROWLEFT']} {esc(labels['back'])}</a>
    <div class="prop-head">
      <div>
        <div class="prop-badges">
          <span class="badge badge-op">{esc(labels['operation'].get(prop['operation'], prop['operation']))}</span>
          <span class="badge badge-{esc(prop['status'])}">{esc(labels['status'].get(prop['status'], prop['status']))}</span>
        </div>
        <h1>{esc(title)}</h1>
        <p class="prop-address">{ICONS['PIN']} {esc(prop['address'])} · {esc(zone_label(prop, lang))}</p>
      </div>
      <p class="prop-price">{money(prop['price_cents'])}</p>
    </div>
    <div class="prop-grid">
      <div class="prop-col">
        <div>
          {gallery_main}
        </div>
        <div class="facts">{facts_html}</div>
{description_html}{features_html}      </div>
      <aside class="prop-aside">
        <div class="panel">
          <div class="agent-strip">
            <img src="/assets/img/retrato-avatar.jpg" alt="{esc(AGENT['name'])}" width="240" height="240" loading="lazy">
            <div>
              <p class="name">{esc(AGENT['name'])}</p>
              <p class="role">{esc(AGENT['role'])}</p>
            </div>
          </div>
          <h2>{esc(labels['aside_title'])}</h2>
          <p style="color:var(--muted);font-size:0.9375rem">{esc(labels['aside_text'])}</p>
          <div class="btn-row" style="margin-top:1.25rem">
            <a class="btn btn-dark" href="{wa_url}" target="_blank" rel="noopener">{ICONS['WHATSAPP']} {esc(labels['aside_wa'])}</a>
            <a class="btn btn-outline-dark" href="tel:{AGENT['phone_e164']}">{ICONS['PHONE']} {esc(AGENT['phone'])}</a>
            <a class="btn btn-outline-dark" href="{mail_url}">{ICONS['MAIL']} {esc(labels['aside_mail'])}</a>
          </div>
          <p class="aside-note">{esc(labels['aside_note'])}</p>
        </div>
      </aside>
    </div>
  </div>
</main>
<div class="mobile-bar">
  <a class="btn btn-dark" href="{wa_url}" target="_blank" rel="noopener">{ICONS['WHATSAPP']} {esc(labels['mobile_wa'])}</a>
  <a class="btn btn-gold" href="tel:{AGENT['phone_e164']}">{ICONS['PHONE']} {esc(labels['mobile_call'])}</a>
</div>
"""
        + bottom
        + "</body>\n</html>\n"
    )


def render_template(name: str, replacements: dict) -> str:
    text = (TEMPLATES / name).read_text(encoding="utf-8")
    for key, value in replacements.items():
        text = text.replace("{{" + key + "}}", value)
    leftovers = re.findall(r"\{\{[A-Z_]+\}\}", text)
    if leftovers:
        raise RuntimeError(f"Quedaron marcas sin reemplazar en {name}: {leftovers}")
    return text


def sitemap(properties: list[dict], state: dict) -> str:
    home_lastmod = state["pages"]["home"]["lastmod"]
    entries = [
        ("/", home_lastmod),
        ("/en/", home_lastmod),
        ("/privacidad/", home_lastmod),
        ("/en/privacy/", home_lastmod),
    ]
    for prop in properties:
        lastmod = state["properties"][prop["slug"]]["lastmod"]
        entries.append((url_for(prop, "es"), lastmod))
        entries.append((url_for(prop, "en"), lastmod))
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for path, lastmod in entries:
        lines.append("  <url>")
        lines.append(f"    <loc>{DOMAIN}{path}</loc>")
        lines.append(f"    <lastmod>{lastmod}</lastmod>")
        lines.append("  </url>")
    lines.append("</urlset>")
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- #
# construcción
# --------------------------------------------------------------------------- #

def copy_static(target: Path) -> None:
    for source in (ROOT / "assets").rglob("*"):
        if source.is_file():
            destination = target / source.relative_to(ROOT)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, destination)


def write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def prune_images(images_dir: Path, properties: list[dict]) -> None:
    keep = {prop["slug"] for prop in properties}
    if not images_dir.exists():
        return
    for folder in images_dir.iterdir():
        if folder.is_dir() and folder.name not in keep:
            shutil.rmtree(folder)
            print(f"  · se borran fotos de {folder.name} (propiedad retirada)")


def clear_pages(target: Path) -> None:
    for name in ("propiedades", "en", "privacidad"):
        folder = target / name
        if folder.exists():
            shutil.rmtree(folder)


def build(target: Path, refresh_images: bool = False, seed_images: Path | None = None) -> dict:
    target.mkdir(parents=True, exist_ok=True)

    print(f"Leyendo {CONVEX_QUERY} de {CONVEX_URL}")
    properties = load_properties()
    if not properties:
        raise RuntimeError("No hay propiedades con fotos: no se regenera el sitio")
    print(f"  {len(properties)} propiedades")

    state = update_state(load_state(), properties)

    images_dir = target / "assets/img/propiedades"
    if seed_images and seed_images.exists() and not images_dir.exists():
        shutil.copytree(seed_images, images_dir)

    print("Fotos")
    assets = {}
    for prop in properties:
        assets[prop["slug"]] = sync_images(prop, images_dir, refresh=refresh_images)
        print(f"  · {prop['slug']}: {assets[prop['slug']]['count']} foto(s)")
    prune_images(images_dir, properties)

    copy_static(target)
    clear_pages(target)

    year = str(date.today().year)
    for lang in ("es", "en"):
        cards = "\n".join(card(prop, lang, assets[prop["slug"]]) for prop in properties)
        page = render_template(f"index.{lang}.html", {
            "CARDS": cards,
            "COUNT": str(len(properties)),
            "YEAR": year,
        })
        write(target / ("index.html" if lang == "es" else "en/index.html"), page)
        print(f"  portada {lang}")

    for prop in properties:
        for lang in ("es", "en"):
            page = property_page(prop, lang, assets[prop["slug"]], state)
            write(target / f"{url_for(prop, lang).strip('/')}/index.html", page)
        print(f"  ficha {prop['slug']}")

    write(target / "privacidad/index.html",
          render_template("privacidad.es.html", {"YEAR": year}))
    write(target / "en/privacy/index.html",
          render_template("privacy.en.html", {"YEAR": year}))
    write(target / "404.html", render_template("404.html", {"YEAR": year}))
    write(target / "sitemap.xml", sitemap(properties, state))
    write(target / "robots.txt",
          "User-agent: *\nAllow: /\n\nSitemap: " + DOMAIN + "/sitemap.xml\n")

    STATE_FILE.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Listo: {target}")
    return {"properties": properties, "state": state}


def compare(published: Path, fresh: Path) -> int:
    """Compara el sitio publicado con el recién generado y cuenta los archivos distintos."""
    if not published.exists():
        print("Todavía no hay public/ con qué comparar")
        return 0
    changed, added, removed = [], [], []
    for path in sorted(fresh.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(fresh)
        other = published / relative
        if not other.exists():
            added.append(str(relative))
        elif other.read_bytes() != path.read_bytes():
            changed.append(str(relative))
    for path in sorted(published.rglob("*")):
        if path.is_file() and not (fresh / path.relative_to(published)).exists():
            removed.append(str(path.relative_to(published)))
    for label, items in (("nuevos", added), ("cambiados", changed), ("sobran", removed)):
        print(f"{label}: {len(items)}")
        for item in items[:40]:
            print(f"  {item}")
    return 0 if not (changed or added or removed) else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Regenera el sitio de mariabarrera.info")
    parser.add_argument("--check", action="store_true",
                        help="genera en un directorio temporal y compara con public/")
    parser.add_argument("--refresh-images", action="store_true",
                        help="vuelve a descargar todas las fotos")
    args = parser.parse_args()

    if args.check:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "site"
            build(target, refresh_images=args.refresh_images,
                  seed_images=PUBLIC / "assets/img/propiedades")
            return compare(PUBLIC, target)

    build(PUBLIC, refresh_images=args.refresh_images)
    return 0


if __name__ == "__main__":
    sys.exit(main())
