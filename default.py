# -*- coding: utf-8 -*-
import sys
import re
import time
from urllib.parse import parse_qsl, quote, urlencode

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin

from resources.lib.api import ApiError, AuthError, MediasetAPI, NotConfigured
from resources.lib.catalog import LISTINGS
from resources.lib.customdialog import show_donation_dialog

ADDON = xbmcaddon.Addon()
HANDLE = int(sys.argv[1])
BASE = sys.argv[0]


def log(msg):
    if ADDON.getSettingBool("debug"):
        xbmc.log("[MediasetInfinityES] %s" % msg, xbmc.LOGINFO)


def url(**kw):
    return "%s?%s" % (BASE, urlencode(kw))


def tr(i):
    return ADDON.getLocalizedString(i)


def add_dir(title, thumb="", plot="", **kw):
    li = xbmcgui.ListItem(label=title)
    li.setArt({"thumb": thumb, "icon": thumb, "poster": thumb})
    li.setInfo("video", {"title": title, "plot": plot})
    xbmcplugin.addDirectoryItem(HANDLE, url(**kw), li, True)


def add_video(title, item_id, thumb="", plot="", live=False):
    li = xbmcgui.ListItem(label=title)
    li.setArt({"thumb": thumb, "icon": thumb, "poster": thumb})
    li.setInfo("video", {"title": title, "plot": plot})
    li.setProperty("IsPlayable", "true")
    xbmcplugin.addDirectoryItem(HANDLE, url(action="play", id=item_id, live="1" if live else "0"), li, False)


def label(it):
    """Título para la lista; los contenidos de pago van enteros en color y con la etiqueta de la suscripción
    al principio (así se ve aunque el título sea largo)."""
    if it.get("premium"):
        return "[COLOR gold][%s] %s[/COLOR]" % (it["premium"], it["title"])
    return it["title"]


def add_movie(it):
    li = xbmcgui.ListItem(label=label(it))
    li.setArt({"thumb": it["thumb"], "icon": it["thumb"], "poster": it["poster"] or it["thumb"],
               "fanart": it["fanart"], "clearlogo": it["clearlogo"]})
    try:  # Kodi 20+: InfoTagVideo
        tag = li.getVideoInfoTag()
        tag.setMediaType("movie")
        tag.setTitle(it["title"])
        tag.setPlot(it["plot"])
        if it["duration"]:
            tag.setDuration(it["duration"])
        if it["year"]:
            tag.setYear(it["year"])
        if it["mpaa"]:
            tag.setMpaa(it["mpaa"])
        if it["genre"]:
            tag.setGenres([it["genre"]])
    except AttributeError:  # Kodi 19
        li.setInfo("video", {"mediatype": "movie", "title": it["title"], "plot": it["plot"], "duration": it["duration"],
                             "year": it["year"], "mpaa": it["mpaa"], "genre": it["genre"]})
    li.setProperty("IsPlayable", "true")
    xbmcplugin.addDirectoryItem(HANDLE, url(action="play", id=it["id"], live="0"), li, False)


def add_series(it):
    li = xbmcgui.ListItem(label=label(it))
    li.setArt({"thumb": it["thumb"], "icon": it["thumb"], "poster": it["poster"] or it["thumb"],
               "fanart": it["fanart"], "clearlogo": it["clearlogo"]})
    try:
        tag = li.getVideoInfoTag()
        tag.setMediaType("tvshow")
        tag.setTitle(it["title"])
        tag.setPlot(it["plot"])
        if it["mpaa"]:
            tag.setMpaa(it["mpaa"])
    except AttributeError:
        li.setInfo("video", {"mediatype": "tvshow", "title": it["title"], "plot": it["plot"], "mpaa": it["mpaa"]})
    # De cada temporada solo se pasa el número/segmento final de la URL para no alargar la URL del plugin.
    segs = ",".join(u.rstrip("/").rsplit("/", 1)[-1] for u in it["seasons"])
    xbmcplugin.addDirectoryItem(HANDLE, url(action="seasons", base=it["url"].rstrip("/"), s=segs, t=it["title"]), li, True)


def add_episode(it):
    li = xbmcgui.ListItem(label=label(it))
    li.setArt({"thumb": it["thumb"], "icon": it["thumb"], "fanart": it["fanart"]})
    try:
        tag = li.getVideoInfoTag()
        tag.setMediaType("episode")
        tag.setTitle(it["title"])
        tag.setPlot(it["plot"])
        if it["duration"]:
            tag.setDuration(it["duration"])
        if it["mpaa"]:
            tag.setMpaa(it["mpaa"])
    except AttributeError:
        li.setInfo("video", {"mediatype": "episode", "title": it["title"], "plot": it["plot"], "duration": it["duration"]})
    li.setProperty("IsPlayable", "true")
    xbmcplugin.addDirectoryItem(HANDLE, url(action="play", id=it["id"], live="0"), li, False)


def show_seasons(params):
    base = params["base"]
    segs = [x for x in params.get("s", "").split(",") if x]
    for seg in segs:
        m = re.match(r"temporada-(\d+)$", seg)
        title = "%s %s" % (tr(30017), m.group(1)) if m else seg.replace("-", " ").capitalize()
        add_dir(title, action="season", url="%s/%s" % (base, seg))
    xbmcplugin.setContent(HANDLE, "seasons")
    xbmcplugin.endOfDirectory(HANDLE)


def show_search(page, text):
    log("búsqueda %r: %d resultados, siguiente=%s" % (text, len(page["items"]), bool(page["next"])))
    if not page["items"]:
        xbmcgui.Dialog().notification("Mediaset Infinity", tr(30019), xbmcgui.NOTIFICATION_INFO, 4000)
    for it in page["items"]:
        {"series": add_series, "episode": add_episode}.get(it["kind"], add_movie)(it)
    n = page["next"]
    if n:
        add_dir(tr(30016), action="searchpage", cid=n["cid"], after=n["after"], ctx=n["ctx"], q=n["q"])
    xbmcplugin.setContent(HANDLE, "videos")
    xbmcplugin.endOfDirectory(HANDLE)


def show_series_categories(api):
    for title, cid in api.series_categories():
        add_dir(title, action="listing", id=cid)
    xbmcplugin.endOfDirectory(HANDLE)


def show_listing(api, list_id, after):
    page = api.listing(list_id, after)
    log("listado %s after=%s: %d elementos, %d omitidos, siguiente=%s" % (
        list_id, after, len(page["items"]), page["skipped"], page["next"]))
    kinds = set()
    for it in page["items"]:
        kinds.add(it["kind"])
        {"series": add_series, "episode": add_episode}.get(it["kind"], add_movie)(it)
    if page["next"]:
        add_dir(tr(30016), action="listing", id=list_id, after=page["next"])
    xbmcplugin.setContent(HANDLE, {"series": "tvshows", "episode": "episodes"}.get(next(iter(kinds)) if len(kinds) == 1 else "", "movies"))
    xbmcplugin.endOfDirectory(HANDLE)


def ensure_login(api):
    """Reutiliza o renueva la sesión guardada; con correo y contraseña inicia sesión, y sin ellos entra como invitado."""
    api.ensure_session(ADDON.getSetting("email"), ADDON.getSetting("password"))
    return True


def do_logout(api):
    """Cierra la sesión: borra los tokens guardados y, si el usuario quiere, el correo y la contraseña de los ajustes."""
    dlg = xbmcgui.Dialog()
    if not dlg.yesno("Mediaset Infinity", tr(30021)):
        return
    api.logout()
    cleared = False
    if (ADDON.getSetting("email") or ADDON.getSetting("password")) and dlg.yesno("Mediaset Infinity", tr(30022)):
        ADDON.setSetting("email", "")
        ADDON.setSetting("password", "")
        cleared = True
    log("sesión cerrada (credenciales de ajustes borradas=%s)" % cleared)
    dlg.ok("Mediaset Infinity", tr(30023) if cleared else tr(30024))


def root():
    for title, list_id in LISTINGS[:1]:
        add_dir(tr(title), action="listing", id=list_id)
    add_dir(tr(30018), action="seriescats")
    for title, list_id in LISTINGS[1:]:
        add_dir(tr(title), action="listing", id=list_id)
    add_dir(tr(30010), action="live")
    add_dir(tr(30012), action="search")
    add_dir(tr(30013), action="settings")
    add_dir(tr(30020), action="logout")
    # No es una carpeta: solo abre un diálogo
    xbmcplugin.addDirectoryItem(HANDLE, url(action="donate"), xbmcgui.ListItem(label=tr(30034)), False)
    xbmcplugin.endOfDirectory(HANDLE)


def list_items(items):
    for it in items:
        if it.get("is_folder"):
            add_dir(it["title"], it["thumb"], it.get("plot", ""), action="children", id=it["id"])
        else:
            add_video(it["title"], it["id"], it["thumb"], it.get("plot", ""))
    xbmcplugin.setContent(HANDLE, "videos")
    xbmcplugin.endOfDirectory(HANDLE)


def _hdr(d):
    """Cabeceras en el formato de inputstream.adaptive: clave=valor&clave=valor, con %XX."""
    return "&".join("%s=%s" % (k, quote(str(v), safe="")) for k, v in d.items())


def play(api, item_id, live):
    s = api.stream(item_id, live)
    log("stream %s protocolo=%s licencia=%s" % (item_id, s["protocol"], bool(s["license_url"])))
    li = xbmcgui.ListItem(path=s["url"])
    li.setProperty("inputstream", "inputstream.adaptive")
    li.setProperty("inputstream.adaptive.manifest_type", s["protocol"])
    if s.get("stream_headers"):
        li.setProperty("inputstream.adaptive.manifest_headers", _hdr(s["stream_headers"]))
        li.setProperty("inputstream.adaptive.stream_headers", _hdr(s["stream_headers"]))
    if s["license_url"]:
        li.setProperty("inputstream.adaptive.license_type", "com.widevine.alpha")
        li.setProperty("inputstream.adaptive.license_key", "%s|%s|R{SSM}|" % (s["license_url"], _hdr(s["license_headers"])))
    if s["protocol"] == "mpd":
        li.setMimeType("application/dash+xml")
    else:
        li.setMimeType("application/vnd.apple.mpegurl")
    li.setContentLookup(False)
    xbmcplugin.setResolvedUrl(HANDLE, True, li)


def router(params):
    action = params.get("action")
    if not action:
        return root()
    if action == "settings":
        return ADDON.openSettings()
    if action == "donate":
        return show_donation_dialog()

    api = MediasetAPI()
    try:
        if action == "logout":
            return do_logout(api)
        if not ensure_login(api):
            return
        log("action=%s params=%s" % (action, params))
        if action == "live":
            for ch in api.live():
                label = "%s  -  %s" % (ch["title"], ch["now"]) if ch["now"] else ch["title"]
                if ch["premium"]:
                    label = "[COLOR gold][%s] %s[/COLOR]" % (ch["premium"], label)
                plot = ch["plot"] + ("\n\n" + tr(30029) % ch["next"] if ch["next"] else "")
                add_video(label, ch["code"], plot=plot.strip(), live=True)
            xbmcplugin.endOfDirectory(HANDLE)
        elif action == "listing":
            show_listing(api, params["id"], params.get("after"))
        elif action == "seriescats":
            show_series_categories(api)
        elif action == "seasons":
            show_seasons(params)
        elif action == "season":
            show_listing(api, api.season_listing_id(params["url"]), None)
        elif action == "catalog":
            list_items(api.catalog())
        elif action == "children":
            list_items(api.children(params["id"]))
        elif action == "search":
            text = xbmcgui.Dialog().input(tr(30012))
            if not text:
                return
            show_search(api.search_catalog(text.strip()), text.strip())
        elif action == "searchpage":
            show_search(api.search_page(params["cid"], params["after"], params.get("ctx", ""), params["q"]), params["q"])
        elif action == "play":
            play(api, params["id"], params.get("live") == "1")
    except NotConfigured as e:
        xbmcgui.Dialog().ok(tr(30030), "%s\n\n%s" % (e, tr(30031)))
    except AuthError as e:
        xbmcgui.Dialog().ok("Mediaset Infinity", "%s\n%s" % (tr(30032), e))
    except ApiError as e:
        if "Sesión" in str(e):
            api.auth.invalidate()  # el próximo intento renovará con el login_token
        log("ApiError: %s" % e)
        xbmcgui.Dialog().notification("Mediaset Infinity", str(e), xbmcgui.NOTIFICATION_ERROR, 6000)
    except Exception as e:  # red, JSON, etc.
        xbmc.log("[MediasetInfinityES] Error: %r" % e, xbmc.LOGERROR)
        xbmcgui.Dialog().notification("Mediaset Infinity", tr(30033) % e, xbmcgui.NOTIFICATION_ERROR, 6000)


if __name__ == "__main__":
    router(dict(parse_qsl(sys.argv[2][1:])))
