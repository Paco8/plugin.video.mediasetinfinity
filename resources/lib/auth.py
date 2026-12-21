# -*- coding: utf-8 -*-
"""Inicio de sesión en Mediaset Infinity España.

Flujo reconstruido a partir de una captura HAR del login web (diciembre 2026):

  1. Gigya (SAP CDC)  POST  login.mediasetinfinity.es/accounts.login
        - si responde errorCode 401020 ("captchaNeeded") hay que superar el reto saptcha:
          GET accounts.risk.saptcha.getChallenge  ->  token con (jti, algo, pattern)
          (el cliente calcula la prueba de trabajo, ver pow.py)
          GET accounts.risk.saptcha.verify?token=<token>|<n>  ->  token validado
          y se repite accounts.login con captchaToken=<token validado>&captchaType=saptcha
        - devuelve sessionInfo.login_token (válido ~1 año)
  2. Gigya  POST accounts.getJWT (login_token)  ->  id_token (vida muy corta)
  3. Mediaset  POST services-ott-prod-fe.mediaset.net/esp/idm/v3.0/account/login
        {appName, gt: id_token, client_id: <deviceId>, include}  ->  sid, caToken, personas
  4. Mediaset  POST .../idm/v3.0/persona/login?sid=<sid>  {caToken, id: <persona>}
        ->  beToken (24 h). Es el que va en "Authorization: Bearer" junto con "x-m-sid".

Con el login_token guardado se pueden repetir los pasos 2-4 sin contraseña ni reto.
"""
import json
import os
import time
import uuid

import requests

from . import pow as pow_solver

SITE = "https://www.mediasetinfinity.es"
GIGYA = "https://login.mediasetinfinity.es"
IDM = "https://services-ott-prod-fe.mediaset.net/esp/idm/v3.0"

# Valores públicos que usa el propio cliente web (aparecen en sus peticiones).
API_KEY = "4_S47BDGOsT5beXni9mKPjUw"
CID = "mediaset-web-mediaset.it programmi-mediaset Default"
APP_NAME = "web//mediasetplay-web/1.7.3-c182024"
SDK_BUILD = "2491"

ERR_CAPTCHA_NEEDED = 401020
ERR_BAD_CREDENTIALS = 403042

TIMEOUT = 20
EXPIRY_MARGIN = 300  # segundos


class AuthError(Exception):
    """Fallo de autenticación (mensaje apto para mostrar al usuario)."""


class MediasetAuth(object):
    def __init__(self, session, state_file, user_agent=None, log=None):
        self.http = session
        self.state_file = state_file
        self._logfn = log
        if user_agent:
            self.http.headers["User-Agent"] = user_agent
        self.state = self._load()
        self._log("Fichero de sesión: %s (existe=%s, beToken=%s, login_token=%s)" % (
            state_file, os.path.exists(state_file), bool(self.state.get("be_token")),
            bool(self.state.get("login_token"))))
        if not self.state.get("device_id"):
            self.state["device_id"] = str(uuid.uuid4())
            self._save()
            self._log("Creado device_id nuevo y guardado el fichero de sesión")

    def _log(self, msg):
        """Nunca se registran contraseñas, correos ni tokens; solo códigos de error y longitudes."""
        if self._logfn:
            self._logfn("[auth] " + msg)

    # ------------------------------------------------------------------ estado
    def _load(self):
        try:
            with open(self.state_file, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, dict) else {}
        except (IOError, OSError, ValueError):
            return {}

    def _save(self):
        folder = os.path.dirname(self.state_file)
        if folder and not os.path.isdir(folder):
            os.makedirs(folder)
        tmp = self.state_file + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(self.state, f)
        os.replace(tmp, self.state_file)

    @property
    def device_id(self):
        return self.state["device_id"]

    @property
    def be_token(self):
        return self.state.get("be_token")

    @property
    def sid(self):
        return self.state.get("sid")

    def has_valid_session(self):
        return bool(self.state.get("be_token")) and time.time() < self.state.get("expires_at", 0)

    def can_renew(self):
        return bool(self.state.get("login_token"))

    def invalidate(self):
        """Descarta solo el beToken (p. ej. tras un 401); el login_token permite renovarlo sin contraseña."""
        for k in ("be_token", "expires_at"):
            self.state.pop(k, None)
        self._save()

    def logout(self):
        keep = {k: self.state[k] for k in ("device_id", "gmid", "ucid") if self.state.get(k)}
        self.state = keep
        self._save()

    # ----------------------------------------------------------------- Gigya
    def _gigya(self, method, endpoint, params):
        common = {
            "APIKey": API_KEY, "cid": CID, "sdk": "js_latest", "sdkBuild": SDK_BUILD,
            "pageURL": SITE + "/", "format": "json",
        }
        common.update(params)
        headers = {"Origin": SITE, "Referer": SITE + "/"}
        url = "%s/%s" % (GIGYA, endpoint)
        try:
            if method == "GET":
                r = self.http.get(url, params=common, headers=headers, timeout=TIMEOUT)
            else:
                r = self.http.post(url, data=common, headers=headers, timeout=TIMEOUT)
            data = r.json()
            self._log("Gigya %s %s -> HTTP %s, errorCode=%s %s" % (
                method, endpoint, r.status_code, data.get("errorCode"),
                self._err_text(data) if data.get("errorCode") else ""))
            return data
        except requests.RequestException as e:
            self._log("Gigya %s %s -> error de red: %r" % (method, endpoint, e))
            raise AuthError("Error de red al conectar con el servicio de cuentas: %s" % e)
        except ValueError:
            self._log("Gigya %s %s -> la respuesta no es JSON" % (method, endpoint))
            raise AuthError("Respuesta inesperada del servicio de cuentas")

    @staticmethod
    def _err_text(resp):
        parts = [str(resp.get("errorMessage") or "")]
        det = resp.get("errorDetails")
        if det and det != resp.get("errorMessage"):
            parts.append(str(det))
        for v in resp.get("validationErrors") or []:
            parts.append("%s: %s" % (v.get("fieldName"), v.get("message")))
        if resp.get("errorFlags"):
            parts.append("flags=%s" % resp["errorFlags"])
        return " | ".join(p for p in parts if p) or "sin detalle"

    def _gigya_check(self, resp, what):
        if resp.get("errorCode", 0) != 0:
            raise AuthError("%s: %s (código %s)" % (what, self._err_text(resp), resp.get("errorCode")))

    def _bootstrap(self):
        """Obtiene (o recupera del disco) las cookies de identidad de Gigya: gmid y ucid.

        El reto anti-bots queda ligado a la cookie gmid (el token del reto lleva UseCookie=true) y al
        User-Agent, y el navegador ya las tiene cuando hace login. Se piden con socialize.getIDs, que es
        lo que hace el SDK de Gigya al arrancar, y se guardan para reutilizarlas en cada arranque."""
        jar = getattr(self.http, "cookies", None)
        if jar is None:
            return
        for name in ("gmid", "ucid"):
            if self.state.get(name):
                jar.set(name, self.state[name], domain=".mediasetinfinity.es", path="/")
        if self.state.get("gmid"):
            self._log("Cookies gmid/ucid recuperadas del fichero de sesión")
            return
        ids = self._gigya("GET", "socialize.getIDs", {"includeTicket": "false"})
        if ids.get("errorCode", 0) != 0 or not ids.get("gmid"):
            self._log("socialize.getIDs no devolvió gmid: %s" % self._err_text(ids))
            return
        for name in ("gmid", "ucid"):
            if ids.get(name):
                self.state[name] = ids[name]
                jar.set(name, ids[name], domain=".mediasetinfinity.es", path="/")
        jar.set("hasGmid", ids.get("hasGmid") or "ver4", domain=".mediasetinfinity.es", path="/")
        self._save()
        self._log("Obtenidas cookies gmid/ucid nuevas (gmid de %d caracteres)" % len(ids["gmid"]))

    def _solve_captcha(self):
        ch = self._gigya("GET", "accounts.risk.saptcha.getChallenge", {})
        self._gigya_check(ch, "No se pudo obtener el reto anti-bots")
        t0 = time.time()
        try:
            solved = pow_solver.solve_token(ch["saptchaToken"])
        except (KeyError, pow_solver.PowError) as e:
            raise AuthError("No se pudo resolver el reto anti-bots: %s" % e)
        self._log("Reto anti-bots resuelto (n=%s) en %.2f s" % (solved.rsplit("|", 1)[1], time.time() - t0))
        v = self._gigya("GET", "accounts.risk.saptcha.verify", {"token": solved})
        self._gigya_check(v, "El reto anti-bots no fue aceptado")
        return v["saptchaToken"]

    def _gigya_login(self, email, password):
        self._bootstrap()
        context = json.dumps({"appName": APP_NAME, "deviceId": self.device_id,
                              "isMainSite": False, "login": True}, separators=(",", ":"))
        data = {
            "loginID": email, "password": password,
            "sessionExpiration": "31536000", "targetEnv": "jssdk",
            "include": "profile,data,emails,subscriptions,preferences,",
            "includeUserInfo": "true", "loginMode": "standard", "lang": "es",
            "source": "showScreenSet", "context": context, "authMode": "cookie",
        }
        resp = self._gigya("POST", "accounts.login", data)
        if resp.get("errorCode") == ERR_CAPTCHA_NEEDED:
            self._log("El servidor pide el reto anti-bots; resolviéndolo")
            data["captchaToken"] = self._solve_captcha()
            data["captchaType"] = "saptcha"
            resp = self._gigya("POST", "accounts.login", data)
        code = resp.get("errorCode", 0)
        if code == ERR_BAD_CREDENTIALS:
            raise AuthError("Correo o contraseña incorrectos")
        if code == ERR_CAPTCHA_NEEDED:
            raise AuthError("El servicio sigue pidiendo verificación anti-bots")
        self._gigya_check(resp, "Login rechazado")
        token = (resp.get("sessionInfo") or {}).get("login_token")
        if not token:
            raise AuthError("El login no devolvió sesión (login_token)")
        self._log("Login en Gigya correcto (login_token de %d caracteres)" % len(token))
        return token

    # --------------------------------------------------------------- Mediaset
    def _idm(self, endpoint, body, params=None):
        headers = {"Origin": SITE, "Referer": SITE + "/"}
        try:
            r = self.http.post("%s/%s" % (IDM, endpoint), params=params, json=body,
                               headers=headers, timeout=TIMEOUT)
            data = r.json()
        except requests.RequestException as e:
            self._log("IDM %s -> error de red: %r" % (endpoint, e))
            raise AuthError("Error de red al conectar con Mediaset: %s" % e)
        except ValueError:
            self._log("IDM %s -> HTTP %s y la respuesta no es JSON" % (endpoint, r.status_code))
            raise AuthError("Respuesta inesperada de Mediaset (HTTP %s)" % r.status_code)
        self._log("IDM %s -> HTTP %s, isOk=%s" % (endpoint, r.status_code, data.get("isOk")))
        if not data.get("isOk"):
            raise AuthError("Mediaset rechazó la petición %s: %s" % (endpoint, json.dumps(data)[:300]))
        return data["response"]

    def _ott_login(self):
        login_token = self.state.get("login_token")
        if not login_token:
            raise AuthError("No hay sesión guardada")
        self._bootstrap()
        jwt = self._gigya("POST", "accounts.getJWT", {"login_token": login_token, "authMode": "cookie"})
        self._gigya_check(jwt, "No se pudo renovar la sesión de la cuenta")

        acc = self._idm("account/login", {
            "appName": APP_NAME, "gt": jwt["id_token"],
            "client_id": self.device_id, "include": "personas,adminBeToken",
        })
        personas = (acc.get("account") or {}).get("personas") or []
        default_id = ((acc.get("account") or {}).get("accountSettings") or {}).get("default")
        persona = next((p for p in personas if p.get("id") == default_id), None) or (personas[0] if personas else None)
        if not persona:
            raise AuthError("La cuenta no tiene ningún perfil")

        sel = self._idm("persona/login", {"caToken": acc["caToken"], "id": persona["id"]},
                        params={"sid": acc["sid"]})
        self.state.update({
            "sid": acc["sid"],
            "be_token": sel["beToken"],
            "expires_at": time.time() + sel.get("duration", 86400000) / 1000.0 - EXPIRY_MARGIN,
            "persona_id": persona["id"],
            "persona_name": persona.get("name", ""),
        })
        self._save()
        self._log("Sesión de Mediaset lista: perfil '%s', beToken de %d caracteres, caduca en %d min; guardada en %s" % (
            persona.get("name", ""), len(sel["beToken"]), (self.state["expires_at"] - time.time()) / 60,
            self.state_file))

    def anonymous_login(self):
        """Sesión de invitado (sin cuenta): solo da acceso a los contenidos gratuitos con anuncios."""
        r = self._idm("anonymous/login", {"appName": APP_NAME, "client_id": self.device_id})
        token = r.get("beToken")
        if not token or not r.get("sid"):
            raise AuthError("El acceso como invitado no devolvió sesión")
        try:
            exp = float(pow_solver.jwt_payload(token).get("exp") or 0)
        except Exception:
            exp = 0
        if exp <= time.time():
            exp = time.time() + 3600
        for k in ("login_token", "persona_id", "persona_name"):
            self.state.pop(k, None)
        self.state.update({"sid": r["sid"], "be_token": token, "expires_at": exp - EXPIRY_MARGIN, "anonymous": True})
        self._save()
        self._log("Sesión de invitado lista (caduca en %d min)" % ((self.state["expires_at"] - time.time()) / 60))

    @property
    def is_anonymous(self):
        return bool(self.state.get("anonymous")) and not self.state.get("login_token")

    # ------------------------------------------------------------------ API
    def login(self, email, password):
        """Login completo con correo y contraseña."""
        self.state["login_token"] = self._gigya_login(email, password)
        self.state.pop("anonymous", None)
        self._save()
        self._ott_login()

    def ensure_session(self, email="", password=""):
        """Garantiza un beToken válido: reutiliza, renueva con login_token, o hace login completo."""
        if self.is_anonymous and email and password:
            self._log("Hay credenciales en los ajustes: se abandona la sesión de invitado")
            self.invalidate()
        if self.has_valid_session():
            self._log("Sesión guardada todavía válida; no hace falta iniciar sesión")
            return
        if self.can_renew():
            self._log("beToken caducado o ausente; intentando renovar con el login_token guardado")
            try:
                self._ott_login()
                return
            except AuthError as e:
                self._log("No se pudo renovar (%s); se usará correo y contraseña" % e)
                self.state.pop("login_token", None)
                self._save()
        if not email or not password:
            self._log("Sin credenciales: se entra como invitado")
            self.anonymous_login()
            return
        self._log("Login completo con correo y contraseña de los ajustes (correo de %d caracteres)" % len(email))
        self.login(email, password)
