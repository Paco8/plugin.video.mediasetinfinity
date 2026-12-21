# -*- coding: utf-8 -*-
"""Resolución del reto "saptcha" (prueba de trabajo) de SAP Customer Data Cloud / Gigya.

No es un captcha visual: el servidor entrega un JWT con tres datos (jti, algo, pattern) y el
cliente debe encontrar el primer número entero n >= 1 tal que el resumen hexadecimal de la
cadena "<jti>.<n>" cumpla la expresión regular `pattern` (sin distinguir mayúsculas).
Es exactamente lo que hace el worker JavaScript oficial (pow.worker.v2.js) en el navegador.
"""
import base64
import hashlib
import json
import re
import time

_ALGOS = {"SHA-1": "sha1", "SHA-256": "sha256", "SHA-384": "sha384", "SHA-512": "sha512"}


class PowError(Exception):
    pass


def jwt_payload(token):
    """Decodifica (sin verificar firma) el payload de un JWT."""
    try:
        part = token.split(".")[1]
        part += "=" * (-len(part) % 4)
        return json.loads(base64.urlsafe_b64decode(part.encode("ascii")).decode("utf-8"))
    except Exception as e:
        raise PowError("Token de reto con formato inesperado: %r" % e)


def solve(jti, pattern, algo="SHA-512", max_tries=50000000, timeout=60.0):
    """Devuelve el primer n >= 1 que cumple el reto."""
    name = _ALGOS.get(algo)
    if name is None:
        raise PowError("Algoritmo de reto no soportado: %s" % algo)
    rx = re.compile(pattern, re.IGNORECASE)
    new = getattr(hashlib, name)
    prefix = jti + "."
    deadline = time.time() + timeout
    n = 0
    while n < max_tries:
        n += 1
        if rx.search(new((prefix + str(n)).encode("utf-8")).hexdigest()):
            return n
        if n % 20000 == 0 and time.time() > deadline:
            break
    raise PowError("No se pudo resolver el reto a tiempo (dificultad demasiado alta)")


def solve_token(challenge_token, **kw):
    """Resuelve un token de reto y devuelve la cadena '<token>|<n>' que espera accounts.risk.saptcha.verify."""
    p = jwt_payload(challenge_token)
    n = solve(p["jti"], p["pattern"], p.get("algo", "SHA-512"), **kw)
    return "%s|%d" % (challenge_token, n)
