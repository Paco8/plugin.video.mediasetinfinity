# -*- coding: utf-8 -*-
"""Obtención del stream de un contenido (cadena reconstruida de una captura HAR, diciembre 2026).

  1. POST services-ott-prod-fe.mediaset.net/esp/playback/v3.0/check?sid=<sid>
        Authorization: Bearer <beToken>
        {"contentId", "streamType": "VOD", "delivery": "Streaming", "createDevice": true, "overrideAppName"}
     -> response.mediaSelector: URL de theplatform + parámetros de la consulta
  2. GET <mediaSelector.url>?format=SMIL&formats=...&assetTypes=...&balance=...&auto=...&tracking=...&delivery=...
        Authorization: Basic base64(":" + beToken)
     -> SMIL con la URL del manifiesto MPEG-DASH, el tipo de protección (commonEncryption) y trackingData (aid, pid)
  3. Licencia Widevine (la pide el reproductor, aquí solo se calcula su URL y cabeceras):
        POST widevine.entitlement.theplatform.eu/wv/web/ModularDrm/getRawWidevineLicense
             ?releasePid=<pid>&account=http://access.auth.theplatform.com/data/Account/<aid>&schema=1.0
        Authorization: Basic base64(":" + beToken)   (la misma cabecera que el SMIL)
        Content-Type: application/octet-stream      (obligatorio: con form-urlencoded da HTTP 500)

El manifiesto y los segmentos se descargan sin credenciales (solo con Origin/Referer de la web).
OJO: en la captura la petición de licencia falló en el navegador (Firefox antiguo), así que la URL y las
cabeceras de licencia están inferidas de la petición, no comprobadas con una respuesta correcta.
"""
import base64
import json
import xml.etree.ElementTree as ET
from urllib.parse import quote

import requests

from .auth import APP_NAME, IDM, SITE  # noqa: F401

OTT = IDM.rsplit("/idm/", 1)[0]  # https://services-ott-prod-fe.mediaset.net/esp
LICENSE_BASE = "https://widevine.entitlement.theplatform.eu/wv/web/ModularDrm/getRawWidevineLicense"
ACCOUNT_BASE = "http://access.auth.theplatform.com/data/Account/"
SMIL_NS = "{http://www.w3.org/2005/SMIL21/Language}"
SMIL_QUERY_KEYS = ("format", "formats", "assetTypes", "balance", "auto", "tracking", "delivery")
TIMEOUT = 20


class PlaybackError(Exception):
    """No se pudo obtener el stream (mensaje apto para mostrar al usuario)."""


class SubscriptionRequired(PlaybackError):
    """El servidor indica que la sesión no tiene derechos sobre el contenido (código PL022)."""


def basic_auth(be_token):
    return "Basic " + base64.b64encode((":" + be_token).encode("utf-8")).decode("ascii")


def _json_or_raise(r, what):
    try:
        data = r.json()
    except ValueError:
        raise PlaybackError("%s: respuesta no válida (HTTP %s)" % (what, r.status_code))
    return data


def playback_check(http, be_token, sid, content_id, stream_type="VOD"):
    # Directos: la web envía {"channelCode": "T5", "streamType": "LIVE", ...} (sin contentId).
    key = "channelCode" if stream_type == "LIVE" else "contentId"
    body = {key: content_id, "streamType": stream_type, "delivery": "Streaming",
            "createDevice": True, "overrideAppName": APP_NAME}
    try:
        r = http.post(OTT + "/playback/v3.0/check", params={"sid": sid}, json=body, timeout=TIMEOUT,
                      headers={"Authorization": "Bearer " + be_token, "Origin": SITE, "Referer": SITE + "/"})
    except requests.RequestException as e:
        raise PlaybackError("Error de red en la comprobación de reproducción: %s" % e)
    data = _json_or_raise(r, "Comprobación de reproducción")
    if not data.get("isOk"):
        err = data.get("error")
        err = err if isinstance(err, dict) else {}
        if err.get("code") == "PL022":  # "The current user doesn't have rights to play contents like the one requested."
            raise SubscriptionRequired("Este contenido requiere una suscripción que tu sesión no tiene")
        raise PlaybackError("Reproducción no permitida: %s" % json.dumps(data, ensure_ascii=False)[:300])
    sel = (data.get("response") or {}).get("mediaSelector")
    if not sel or not sel.get("url"):
        raise PlaybackError("La comprobación no devolvió el selector de medios")
    return sel


def parse_smil(text):
    """Devuelve (url_manifiesto, protegido, trackingData:dict). Lanza PlaybackError si el SMIL es un error."""
    try:
        root = ET.fromstring(text.encode("utf-8") if isinstance(text, str) else text)
    except ET.ParseError as e:
        raise PlaybackError("SMIL ilegible: %s" % e)
    refs = list(root.iter(SMIL_NS + "ref"))
    if not refs:
        raise PlaybackError("El SMIL no contiene ningún vídeo")
    ref = next((x for x in refs if "dash" in (x.get("type") or "")), refs[0])
    params = {p.get("name"): p.get("value") for p in ref.iter(SMIL_NS + "param")}
    if params.get("isException") == "true" or params.get("exception"):
        raise PlaybackError("El servicio rechazó el contenido: %s (%s)" % (
            params.get("exception") or "error", params.get("responseCode", "?")))
    tracking = {}
    for part in (params.get("trackingData") or "").split("|"):
        k, _, v = part.partition("=")
        if k:
            tracking[k] = v
    return ref.get("src"), (ref.get("security") or "").lower() == "commonencryption", tracking


def get_stream(http, auth, content_id, stream_type="VOD", user_agent=None):
    """Devuelve dict: url, protocol, license_url, license_headers, stream_headers."""
    be = auth.be_token
    if not be:
        raise PlaybackError("No hay sesión iniciada")
    sel = playback_check(http, be, auth.sid, content_id, stream_type)
    params = {k: sel[k] for k in SMIL_QUERY_KEYS if k in sel}
    # Algunos vídeos (p. ej. noticias) usan link-ott-prod.mediaset.net/smil, que exige además publicUrl
    # (responde HTTP 400 sin él). Comprobado con mediaset_noticias_test.py.
    if sel.get("publicUrl"):
        params = {k: v for k, v in sel.items() if k != "url"}
    try:
        r = http.get(sel["url"], params=params, timeout=TIMEOUT, headers={
            "Authorization": basic_auth(be), "Origin": SITE, "Referer": SITE + "/"})
    except requests.RequestException as e:
        raise PlaybackError("Error de red al pedir el vídeo: %s" % e)
    if r.status_code >= 400:
        err = PlaybackError("El servicio de vídeo respondió HTTP %s" % r.status_code)
        err.detail = "assetTypes=%s formats=%s respuesta=%s" % (
            params.get("assetTypes"), params.get("formats"), " ".join((r.text or "").split())[:900])
        raise err
    url, protected, tr = parse_smil(r.text)
    if not url:
        raise PlaybackError("El SMIL no indica la dirección del vídeo")

    web = {"Origin": SITE, "Referer": SITE + "/"}
    if user_agent:
        web["User-Agent"] = user_agent
    out = {"url": url, "protocol": "hls" if ".m3u8" in url else "mpd",
           "license_url": "", "license_headers": {}, "stream_headers": web}
    if protected:
        if not tr.get("pid") or not tr.get("aid"):
            raise PlaybackError("El SMIL no trae los datos de licencia (pid/aid)")
        out["license_url"] = "%s?releasePid=%s&account=%s&schema=1.0" % (
            LICENSE_BASE, tr["pid"], quote(ACCOUNT_BASE + tr["aid"], safe=""))
        # Content-Type explícito: sin él Kodi envía application/x-www-form-urlencoded y el servidor responde
        # 500 "Unable to parse form content" (comprobado con mediaset_license_test.py).
        out["license_headers"] = {"Authorization": basic_auth(be), "Content-Type": "application/octet-stream",
                                  "Origin": SITE, "Referer": SITE + "/"}
    return out
