# -*- coding: utf-8 -*-
"""Capa de acceso a Mediaset Infinity España.

Toda la configuración de URLs y nombres de campos está en resources/endpoints.json,
para poder ajustarla sin tocar el código.
"""
import json
import os

import requests
import xbmc
import xbmcaddon
import xbmcvfs

from .auth import AuthError, MediasetAuth  # noqa: F401  (AuthError se reexporta)
from . import catalog
from .playback import PlaybackError, SubscriptionRequired, get_stream

ADDON = xbmcaddon.Addon()
PROFILE = xbmcvfs.translatePath(ADDON.getAddonInfo("profile"))
ADDON_PATH = xbmcvfs.translatePath(ADDON.getAddonInfo("path"))
TOKEN_FILE = os.path.join(PROFILE, "session.json")
CONFIG_FILE = os.path.join(ADDON_PATH, "resources", "endpoints.json")


def _log(msg):
    """Log del login (sin contraseñas ni tokens) siempre visible en kodi.log."""
    xbmc.log("[MediasetInfinityES] %s" % msg, xbmc.LOGINFO)


class NotConfigured(Exception):
    """Falta un endpoint en endpoints.json."""


class ApiError(Exception):
    """Error devuelto por el servicio."""


def _dig(data, path):
    """Obtiene un valor anidado con ruta tipo 'a.b.0.c'. Ruta vacía devuelve data."""
    if not path:
        return data
    for part in path.split("."):
        if isinstance(data, list):
            try:
                data = data[int(part)]
            except (ValueError, IndexError):
                return None
        elif isinstance(data, dict):
            data = data.get(part)
        else:
            return None
        if data is None:
            return None
    return data


class MediasetAPI(object):
    def __init__(self):
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            self.cfg = json.load(f)
        self.session = requests.Session()
        self.auth = MediasetAuth(self.session, TOKEN_FILE, self.cfg.get("user_agent"), log=_log)

    # ---------- sesión ----------
    @property
    def token(self):
        return self.auth.be_token if self.auth.has_valid_session() else None

    def ensure_session(self, email="", password=""):
        """Login, renovación o reutilización de la sesión guardada (lanza AuthError si no se puede)."""
        self.auth.ensure_session(email, password)

    def logout(self):
        self.auth.logout()

    def _auth_headers(self):
        # Mismas cabeceras que usa el cliente web en sus llamadas autenticadas (GraphQL / servicios).
        if not self.auth.be_token:
            return {}
        return {"authorization": "Bearer " + self.auth.be_token, "x-m-sid": self.auth.sid or ""}

    # ---------- peticiones ----------
    def _need(self, section, key="url"):
        value = self.cfg.get(section, {}).get(key, "")
        if not value or "REEMPLAZAR" in value:
            raise NotConfigured("Falta '%s.%s' en endpoints.json" % (section, key))
        return value

    def _get_json(self, url, params=None):
        r = self.session.get(url, params=params, headers=self._auth_headers(), timeout=20)
        if r.status_code in (401, 403):
            raise ApiError("Sesión no válida o contenido solo para suscriptores (HTTP %d)" % r.status_code)
        r.raise_for_status()
        return r.json()

    # ---------- listados ----------
    def _items(self, data, section, extra_fields=True):
        c = self.cfg[section]
        out = []
        for raw in _dig(data, c.get("items_path", "")) or []:
            item = {
                "id": str(_dig(raw, c.get("id_field", "id"))),
                "title": _dig(raw, c.get("title_field", "title")) or "(sin título)",
                "thumb": _dig(raw, c.get("thumb_field", "image")) or "",
            }
            if extra_fields:
                item["plot"] = _dig(raw, c.get("plot_field", "description")) or ""
                item["is_folder"] = bool(_dig(raw, c.get("is_folder_field", "has_children")))
            out.append(item)
        return out

    def live(self):
        """Canales en directo: [{"code","title","now","next","plot"}]."""
        try:
            return catalog.live_channels(self.session, self.cfg.get("user_agent"))
        except catalog.CatalogError as e:
            raise ApiError(str(e))

    def catalog(self):
        return self._items(self._get_json(self._need("catalog")), "catalog")

    def children(self, item_id):
        url = self._need("children").replace("{id}", item_id)
        return self._items(self._get_json(url), "children")

    def search(self, text):
        c = self.cfg["search"]
        data = self._get_json(self._need("search"), params={c.get("query_param", "q"): text})
        return self._items(data, "children")

    # ---------- catálogo (GraphQL) ----------
    def listing(self, list_id, after=None):
        """Página de un listado paginado (p. ej. Cine). Renueva la sesión y reintenta una vez si caducó."""
        ua = self.cfg.get("user_agent")
        for attempt in (1, 2):
            try:
                return catalog.listing(self.session, self.auth, list_id, after, user_agent=ua)
            except catalog.SessionExpired as e:
                if attempt == 2:
                    raise ApiError(str(e))
                _log("Sesión rechazada por el catálogo (%s); renovando" % e)
                self.auth.invalidate()
                self.auth.ensure_session()  # con el login_token guardado; AuthError si no es posible
            except catalog.CatalogError as e:
                raise ApiError(str(e))

    def _renewing(self, fn):
        """Ejecuta fn(); si el catálogo rechaza la sesión, la renueva y reintenta una vez."""
        for attempt in (1, 2):
            try:
                return fn()
            except catalog.SessionExpired as e:
                if attempt == 2:
                    raise ApiError(str(e))
                _log("Sesión rechazada por el catálogo (%s); renovando" % e)
                self.auth.invalidate()
                self.auth.ensure_session()
            except catalog.CatalogError as e:
                raise ApiError(str(e))

    def search_catalog(self, text):
        ua = self.cfg.get("user_agent")
        return self._renewing(lambda: catalog.search(self.session, self.auth, text, ua))

    def search_page(self, cid, after, ctx, text):
        ua = self.cfg.get("user_agent")
        return self._renewing(lambda: catalog.search_page(self.session, self.auth, cid, after, ctx, text, ua))

    def season_listing_id(self, season_url):
        """Id del listado de episodios de una temporada."""
        try:
            return catalog.season_listing_id(self.session, season_url, self.cfg.get("user_agent"))
        except catalog.CatalogError as e:
            raise ApiError(str(e))

    def series_categories(self):
        return catalog.series_categories(self.session, self.cfg.get("user_agent"))

    # ---------- reproducción ----------
    def stream(self, item_id, live=False):
        """Devuelve dict: url, protocol ('mpd'|'hls'), license_url, license_headers, stream_headers."""
        try:
            return get_stream(self.session, self.auth, item_id, "LIVE" if live else "VOD",
                              self.cfg.get("user_agent"))
        except SubscriptionRequired as e:
            msg = str(e)
            if self.auth.is_anonymous:
                msg += " (entraste como invitado; si la tienes, pon tu correo y contraseña en los ajustes)"
            _log("Sin derechos para %s %s (%s)" % ("el canal" if live else "el contenido", item_id,
                                                   "invitado" if self.auth.is_anonymous else "con cuenta"))
            raise ApiError(msg)
        except PlaybackError as e:
            if getattr(e, "detail", ""):
                _log("Detalle del error de vídeo (%s): %s" % (item_id, e.detail))
            raise ApiError(str(e))
