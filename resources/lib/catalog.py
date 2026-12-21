# -*- coding: utf-8 -*-
"""Listados del catálogo (reconstruido de capturas HAR, diciembre 2026).

La web consulta un servicio GraphQL con consultas persistidas (solo se envía el hash):

  GET https://ottesp.api-graph.mediaset.it/?extensions={"persistedQuery":{"version":1,"sha256Hash":<hash>}}
                                           &variables={...}
  Cabeceras: Authorization: Bearer <beToken>, x-m-sid, x-m-device-id, x-m-app-version, x-m-platform,
             x-m-property (más Origin/Referer). La cabecera x-m-user-context que envía el navegador NO es
             necesaria (comprobado con mediaset_catalog_test.py).

Listado paginado ("listingpage": Cine, Documentales...): variables {id, first, pageType:"listing", after, context}.
El cursor "after" es el índice del último elemento recibido: la primera página se pide sin "after" y la
siguiente con after=<pageInfo.endCursor>.
"""
import base64
import json
import re
from urllib.parse import quote, urlencode

import requests

from .auth import SITE

GRAPH = "https://ottesp.api-graph.mediaset.it/"
HASH_LISTING = "1070c09432f4653ff8f7058c40878a3467d2ba3e713a6260967ddc74876bfeb2"
LISTING_CONTEXT = '{"a":{"flags":["SHOW_TITLE"],"layout":"GRID","template":"POSTER"},"pt":"listing"}'
PAGE_SIZE = 24
HASH_SEARCH = "c5744ddaae4d9d63860396b31f5e0688f935d31ef151f2c62c618848f4e79b78"
SEARCH_SIZE = 10
NOWNEXT_URL = "https://services-ott-prod-fe.mediaset.net/esp/static/nownext/v3.0/nownext.json"
IMG_BASE = "https://img-prod-api2.mediasetplay.mediaset.it/api/images/%s/v5/esp/%s/%s/%d/%d?r=%s"
TIMEOUT = 25

# (título, id del listado) — del menú "A la carta" de la web. Solo "Cine" está verificado con una captura.
# (id de la cadena traducible, id del listado)
LISTINGS = [
    (30025, "5K9iPYslnBNd5zwROFPIhh"),
    (30026, "6PHwEls0yEwZ9Hjyka5O2p"),
    (30027, "3yFbVNATdp5EhnjasrpumN"),
    (30028, "6M7jPbhEtMAKH7cWFQDVT1"),
]
PLAYABLE_TYPES = ("movie",)

# Series: categorías de "Series y miniseries" (id del listado = parte tras "_e" de /explorar/<slug>_e<id>).
SERIES_CATEGORIES = [("Series destacadas", "40ehXmnpHPgBJQeRYpzLKj")]
SERIES_URL = SITE + "/series-y-miniseries"
# Los episodios de una temporada se piden con un id = "m:" + base64 de una URL de feed de theplatform que
# contiene el número interno de la temporada (subBrandId), que solo aparece en el HTML de la página de la temporada.
FEED_TEMPLATE = ("https://feed.entertainment.tv.theplatform.eu/f/RJmEdr/mfe-esp-prod-all-programs-v3?byCustomValue="
                 "{subBrandId}{%s}&sort=:publishInfo_lastPublished|desc,tvSeasonEpisodeNumber|desc")


class CatalogError(Exception):
    """Fallo al consultar el catálogo (mensaje apto para mostrar al usuario)."""


class SessionExpired(CatalogError):
    pass


def image_url(images, kinds, width, height):
    """URL de la primera imagen cuyo tipo esté en `kinds` (en orden de preferencia), o ''."""
    for kind in kinds:
        for img in images or []:
            if img.get("type") == kind and img.get("id") and img.get("r"):
                return IMG_BASE % (img.get("engine", "mp"), img["id"], kind, width, height, quote(img["r"], safe=""))
    return ""


def parse_item(raw):
    """Convierte un elemento del listado en un dict plano. Devuelve None si no es un contenido reproducible."""
    link = raw.get("cardLink") or {}
    cid = raw.get("guid") or link.get("referenceId")
    if not cid or link.get("referenceType") not in PLAYABLE_TYPES:
        return None
    imgs = raw.get("cardImages") or []
    desc = raw.get("description") or ""
    m = re.match(r"^\s*([A-Z]{2,3})\s*,\s*(\d{4})\s*\|", desc)
    meta = raw.get("cardEditorialMetadataV2") or raw.get("cardEditorialMetadata") or ""
    genre = meta.split("|")[0].strip() if "|" in meta else ""
    return {
        "id": cid,
        "title": raw.get("cardTitle") or raw.get("title") or "(sin título)",
        "plot": raw.get("cardText") or (desc.split("|", 1)[1].strip() if "|" in desc else desc),
        "duration": int(raw["duration"]) if str(raw.get("duration") or "").isdigit() else 0,
        "year": int(m.group(2)) if m else 0,
        "country": m.group(1) if m else (raw.get("country") or ""),
        "genre": genre,
        "mpaa": raw.get("cardEditorialMetadataRating") or "",
        "premium": premium_tag(raw),
        "poster": image_url(imgs, ("image_vertical", "image_header_poster"), 336, 504),
        "thumb": image_url(imgs, ("image_vertical", "image_header_poster"), 168, 252),
        "fanart": image_url(imgs, ("image_horizontal_cover", "image_keyframe_poster"), 1280, 720),
        "clearlogo": image_url(imgs, ("logo_horizontal",), 400, 150),
    }


# channelLabels de los elementos: "Mitele_SVOD" = solo con suscripción Infinity+; "AContraPlus" = A Contra+.
# Sin etiquetas (o solo "International") = contenido gratuito con anuncios.
PREMIUM_LABELS = {"Mitele_SVOD": "Infinity+", "AContraPlus": "A Contra+"}


def premium_tag(raw):
    """Nombre de la suscripción necesaria ('Infinity+', ...) o '' si el contenido es gratuito."""
    tags = []
    for lab in raw.get("channelLabels") or []:
        name = PREMIUM_LABELS.get((lab or {}).get("id"))
        if name and name not in tags:
            tags.append(name)
    return " / ".join(tags)


def _base(raw, poster_kinds, thumb_kinds, fanart_kinds):
    imgs = raw.get("cardImages") or []
    return {
        "premium": premium_tag(raw),
        "poster": image_url(imgs, poster_kinds, 336, 504),
        "thumb": image_url(imgs, thumb_kinds, 168, 252),
        "fanart": image_url(imgs, fanart_kinds, 1280, 720),
        "clearlogo": image_url(imgs, ("logo_horizontal",), 400, 150),
    }


def season_number(url):
    m = re.search(r"/temporada-(\d+)/?$", url or "")
    return int(m.group(1)) if m else 0


def parse_series(raw):
    """Serie del listado: {"kind":"series","id","title","plot","url","seasons":[url,...],...} o None."""
    link = raw.get("cardLink") or {}
    if raw.get("__typename") != "SeriesItem" or not isinstance(link, dict) or not link.get("value"):
        return None
    meta = raw.get("cardEditorialMetadataV2") or raw.get("cardEditorialMetadata") or ""
    d = _base(raw, ("image_vertical", "image_header_poster", "logo_squared"),
              ("image_vertical", "image_header_poster", "logo_squared"),
              ("image_horizontal_cover", "image_keyframe_poster", "image_header_poster"))
    d.update(kind="series", id=raw.get("guid") or link.get("referenceId") or "",
             title=raw.get("cardTitle") or "(sin título)", plot=raw.get("cardText") or "",
             genre=meta.split("|")[0].strip(), mpaa=raw.get("cardEditorialMetadataRating") or "",
             url=link["value"],
             seasons=[(s.get("cardLink") or {}).get("value") for s in raw.get("seasons") or []
                      if (s.get("cardLink") or {}).get("value")])
    return d


def parse_episode(raw):
    link = raw.get("cardLink") or {}
    cid = raw.get("guid") or link.get("referenceId")
    if not cid or link.get("referenceType") != "video":
        return None
    d = _base(raw, ("image_keyframe_poster",), ("image_keyframe_poster",), ("image_keyframe_poster",))
    d.update(kind="episode", id=cid, title=raw.get("cardTitle") or raw.get("title") or "(sin título)",
             plot=raw.get("cardText") or raw.get("description") or "",
             duration=int(raw["duration"]) if str(raw.get("duration") or "").isdigit() else 0,
             mpaa=raw.get("cardEditorialMetadataRating") or "")
    return d


def parse_any(raw):
    m = parse_item(raw)
    if m:
        m["kind"] = "movie"
        return m
    return parse_series(raw) or parse_episode(raw)


def graph_get(http, auth, sha256, variables, user_agent=None):
    if not auth.be_token:
        raise SessionExpired("Sesión no válida: no hay sesión iniciada")
    headers = {
        "Authorization": "Bearer " + auth.be_token, "x-m-sid": auth.sid or "",
        "x-m-device-id": auth.device_id, "x-m-app-version": "1.7.3", "x-m-platform": "WEB",
        "x-m-property": "MITELE", "Content-Type": "application/json", "Accept": "*/*",
        "Origin": SITE, "Referer": SITE + "/",
    }
    if user_agent:
        headers["User-Agent"] = user_agent
    qs = urlencode({
        "extensions": json.dumps({"persistedQuery": {"version": 1, "sha256Hash": sha256}}, separators=(",", ":")),
        "variables": json.dumps(variables, separators=(",", ":"), sort_keys=True)})
    try:
        r = http.get(GRAPH + "?" + qs, headers=headers, timeout=TIMEOUT)
    except requests.RequestException as e:
        raise CatalogError("Error de red al consultar el catálogo: %s" % e)
    if r.status_code in (401, 403):
        raise SessionExpired("Sesión no válida (HTTP %d)" % r.status_code)
    try:
        data = r.json()
    except ValueError:
        raise CatalogError("Respuesta no válida del catálogo (HTTP %s)" % r.status_code)
    if r.status_code != 200 or data.get("errors"):
        raise CatalogError("El catálogo respondió con error: %s" % json.dumps(data.get("errors") or data, ensure_ascii=False)[:300])
    return data.get("data") or {}


def listing(http, auth, list_id, after=None, first=PAGE_SIZE, user_agent=None):
    """Una página de un listado: {"title", "items":[...], "next": cursor|None, "skipped": n}."""
    variables = {"id": list_id, "first": first, "pageType": "listing"}
    if after:
        variables.update(after=str(after), context=LISTING_CONTEXT)
    res = graph_get(http, auth, HASH_LISTING, variables, user_agent).get("result1")
    if not res:
        raise CatalogError("El catálogo no devolvió el listado solicitado")
    conn = res.get("itemsConnection") or {}
    parsed = [parse_any(x) for x in conn.get("items") or []]
    items = [p for p in parsed if p]
    page = conn.get("pageInfo") or {}
    nxt = page.get("endCursor") if page.get("hasNextPage") else None
    return {"title": res.get("title") or "", "items": items, "next": nxt, "skipped": len(parsed) - len(items)}


def season_listing_id(http, season_url, user_agent=None):
    """Id del listado de episodios de una temporada (lee el HTML público de la página de la temporada)."""
    headers = {"Origin": SITE, "Referer": SITE + "/", "Accept": "text/html"}
    if user_agent:
        headers["User-Agent"] = user_agent
    try:
        r = http.get(season_url, headers=headers, timeout=TIMEOUT)
    except requests.RequestException as e:
        raise CatalogError("Error de red al leer la temporada: %s" % e)
    if r.status_code != 200:
        raise CatalogError("No se pudo abrir la página de la temporada (HTTP %s)" % r.status_code)
    sb = find_subbrand(r.text)
    if not sb:
        raise CatalogError("No se encontraron los episodios de esta temporada")
    return "m:" + base64.b64encode((FEED_TEMPLATE % sb).encode()).decode()


def find_subbrand(html):
    t = html.replace("\\", "")
    m = re.search(r'"title":"Episodios","link":\{[^{}]*?"referenceId":"MS\d+\|MT\d+\|sb(\d+)"', t)
    if not m:
        m = re.search(r'"referenceId":"MS\d+\|MT\d+\|sb(\d+)"', t)
    return m.group(1) if m else None


def series_categories(http, user_agent=None):
    """Categorías de la portada de series: [(título, id)]; si falla, la lista fija."""
    try:
        headers = {"Origin": SITE, "Referer": SITE + "/", "Accept": "text/html"}
        if user_agent:
            headers["User-Agent"] = user_agent
        r = http.get(SERIES_URL, headers=headers, timeout=TIMEOUT)
        t = r.text.replace("\\", "")
        found, seen = [], set()
        for slug, cid in re.findall(r"/explorar/([a-z0-9-]+)_e([A-Za-z0-9]{10,30})", t):
            if cid not in seen:
                seen.add(cid)
                found.append((slug.replace("-", " ").capitalize(), cid))
        if found:
            return found
    except Exception:
        pass
    return list(SERIES_CATEGORIES)


def _search_collections(data):
    page = (data or {}).get("getSearchPage") or {}
    for ac in (page.get("areaContainersConnection") or {}).get("areaContainers") or []:
        for area in ac.get("areas") or []:
            for sec in area.get("sections") or []:
                for coll in sec.get("collections") or []:
                    yield sec, coll


def parse_search(data, query):
    """Resultados de la búsqueda: la colección principal (sin título; series, películas...) con su paginación.

    Devuelve {"items": [...], "next": {"cid","after","ctx","q"}|None}. La sección "Video" (clips sueltos)
    se ignora.
    """
    for sec, coll in _search_collections(data):
        if sec.get("title") or coll.get("__typename") != "MixedCollection":
            continue
        conn = coll.get("itemsConnection") or {}
        items = [p for p in (parse_any(x) for x in conn.get("items") or []) if p]
        pi = conn.get("pageInfo") or {}
        nxt = None
        if pi.get("hasNextPage") and pi.get("endCursor") is not None:
            nxt = {"cid": coll.get("id"), "after": str(pi["endCursor"]), "ctx": pi.get("context") or "", "q": query}
        return {"items": items, "next": nxt}
    return {"items": [], "next": None}


def search(http, auth, query, user_agent=None):
    data = graph_get(http, auth, HASH_SEARCH, {"first": SEARCH_SIZE, "property": "search", "query": query,
                                               "uxReference": "filteredSearch"}, user_agent)
    return parse_search(data, query)


def search_page(http, auth, cid, after, ctx, query, user_agent=None):
    """Páginas siguientes de una búsqueda (consulta de listado con id "<colección>|<texto>")."""
    variables = {"id": "%s|%s" % (cid, query), "first": SEARCH_SIZE, "after": str(after), "pageType": "homepage"}
    if ctx:
        variables["context"] = ctx
    res = graph_get(http, auth, HASH_LISTING, variables, user_agent).get("result1")
    if not res:
        raise CatalogError("La búsqueda no devolvió más resultados")
    conn = res.get("itemsConnection") or {}
    items = [p for p in (parse_any(x) for x in conn.get("items") or []) if p]
    pi = conn.get("pageInfo") or {}
    nxt = None
    if pi.get("hasNextPage") and pi.get("endCursor") is not None:
        nxt = {"cid": cid, "after": str(pi["endCursor"]), "ctx": ctx, "q": query}
    return {"items": items, "next": nxt}


CHANNEL_PLANS = {"Mitele_SVOD": "Infinity+", "AContraPlus_SVOD": "A Contra+", "FightSports_SVOD": "Fight Sports"}


def channel_plan(rights):
    """Suscripción necesaria para un canal ('' si tiene acceso gratuito con anuncios)."""
    rights = rights or []
    if any(r.endswith("_AVOD") or r == "AVOD" for r in rights):
        return ""
    for r in rights:
        if r in CHANNEL_PLANS:
            return CHANNEL_PLANS[r]
    return "de pago" if any("SVOD" in r for r in rights) else ""


def parse_channels(data):
    """nownext.json -> [{"code","title","now","next","plot"}] (solo canales de TV con callSign)."""
    resp = (data or {}).get("response") or {}
    listings = resp.get("listings") or {}
    out = []
    for st in (resp.get("stations") or {}).values():
        code = st.get("callSign")
        if not code or st.get("mediasetstation$channelType", "TV") != "TV":
            continue
        cur = ((listings.get(code) or {}).get("currentListing") or {})
        nxt = ((listings.get(code) or {}).get("nextListing") or {})
        now = (cur.get("program") or {}).get("title") or cur.get("mediasetlisting$epgTitle") or ""
        nxt_t = (nxt.get("program") or {}).get("title") or nxt.get("mediasetlisting$epgTitle") or ""
        plot = cur.get("description") or (cur.get("program") or {}).get("description") or ""
        out.append({"premium": channel_plan(st.get("mediasetstation$channelsRights")), "code": code, "title": st.get("title") or code, "now": now, "next": nxt_t, "plot": plot})
    out.sort(key=lambda c: c["title"].lower())
    return out


def live_channels(http, user_agent=None):
    headers = {"Origin": SITE, "Referer": SITE + "/", "Accept": "application/json"}
    if user_agent:
        headers["User-Agent"] = user_agent
    try:
        r = http.get(NOWNEXT_URL, headers=headers, timeout=TIMEOUT)
        data = r.json()
    except (requests.RequestException, ValueError) as e:
        raise CatalogError("No se pudo obtener la lista de canales: %s" % e)
    chans = parse_channels(data)
    if not chans:
        raise CatalogError("La lista de canales está vacía")
    return chans
