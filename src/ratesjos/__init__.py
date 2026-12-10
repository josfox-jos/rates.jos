"""JFX rates.jos — montos en JCM (JOSFOX Constant Money). Sólo biblioteca estándar.

    1 JCM = el poder de compra de 1.00 USD el 1 de enero de 2025.

    jcm_por_unidad(X) = (1 / X_por_USD) × CPI_US(ene 2025) / CPI_US(último mes publicado)

Cada consulta va directo a la fuente oficial de esa moneda (sin llaves):
    USD          CPI-U de EE. UU.: FRED (CPIAUCNS), respaldo BLS
    EUR          Banco Central Europeo
    GBP          Banco de Inglaterra (XUDLUSS)
    COP          Banco de la República, TRM (datos.gov.co)
    MXN y otras  Reserva Federal, H.10   (MXN por Banxico si hay BANXICO_TOKEN)

Defensas (las mismas en el cliente Node, bin/ratesjos.mjs):
    · sólo HTTPS a hosts fijos, sin seguir redirecciones (el token de Banxico no sale de banxico.org.mx)
    · respuestas de 2 MB como máximo
    · todo dato de una fuente se valida: número finito, fecha real y no futura, tipo de cambio
      dentro de BANDAS, CPI de enero 2025 igual al publicado (CPI_BASE)
    · un dato viejo da aviso; uno demasiado viejo, error
    · cualquier respuesta malformada es RatesError (código 5), nunca un traceback

    >>> import ratesjos
    >>> ratesjos.convertir(200, "MXN")["jcm"]
"""
from __future__ import annotations

import csv
import io
import json
import math
import os
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta

__version__ = "0.2.0"
NOMBRE = "JFX rates.jos"
POWERED_BY = "Powered by .jos — #JOSFOX.AI"
EPOCA_CPI = "2025-01"
# CPI-U sin ajuste estacional de enero 2025. El BLS no revisa la serie sin ajustar:
# si una fuente da otro valor, la fuente está mal, no la constante.
CPI_BASE = 317.671
UA = f"ratesjos/{__version__} (+https://github.com/josfox-jos/rates.jos)"

MAX_BYTES = 2_000_000
MAX_MONTO = 1e15            # más allá, un float ya no guarda centavos
DIAS_AVISO, DIAS_ERROR = 10, 45            # antigüedad del tipo de cambio
MESES_AVISO_CPI, MESES_ERROR_CPI = 3, 9    # antigüedad del CPI

HOSTS = {
    "fred.stlouisfed.org", "api.bls.gov", "data-api.ecb.europa.eu", "www.bankofengland.co.uk",
    "www.datos.gov.co", "www.federalreserve.gov", "www.banxico.org.mx",
}

# Columna del H.10 → (moneda, True si la columna es USD por unidad y hay que invertir)
H10 = {
    "RXI_N.B.MX": ("MXN", False), "RXI$US_N.B.EU": ("EUR", True), "RXI$US_N.B.UK": ("GBP", True),
    "RXI_N.B.CH": ("CNY", False), "RXI_N.B.CA": ("CAD", False), "RXI_N.B.JA": ("JPY", False),
    "RXI_N.B.BZ": ("BRL", False), "RXI_N.B.IN": ("INR", False), "RXI_N.B.KO": ("KRW", False),
    "RXI_N.B.SZ": ("CHF", False), "RXI$US_N.B.AL": ("AUD", True),
}
MONEDAS = sorted({"USD", "EUR", "GBP", "COP", *(m for m, _ in H10.values())})

# Unidades por USD fuera de esta banda = dato invertido, en otra escala o roto.
# Anchas a propósito (≈3× el rango de los últimos 20 años). Misma tabla en bin/ratesjos.mjs:
# tests/test_ratesjos.py falla si difieren.
BANDAS = {"AUD": [0.8, 3], "BRL": [1.5, 20], "CAD": [0.8, 3], "CHF": [0.4, 2.5], "CNY": [3, 15], "COP": [1000, 12000], "EUR": [0.4, 2], "GBP": [0.3, 1.5], "INR": [30, 250], "JPY": [50, 500], "KRW": [500, 3500], "MXN": [5, 60]}

_MONTO = re.compile(r"^(\d{1,3}(,\d{3})+|\d+)(\.\d+)?$")
_FECHA = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_MES = re.compile(r"^\d{4}-\d{2}$")


class RatesError(Exception):
    """Error con código de salida: 4 moneda no soportada, 5 fuente no disponible o dato inválido,
    64 uso incorrecto."""

    def __init__(self, mensaje: str, codigo: int = 5):
        super().__init__(mensaje)
        self.codigo = codigo


def _limpio(s, n: int = 200) -> str:
    """Texto de una fuente o del usuario, apto para la terminal: sin controles ni escapes ANSI."""
    return re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", str(s))[:n]


def parse_monto(texto: str) -> float:
    """«200», «1,000.50», «0.5». Nada de nan, inf, negativos, exponentes ni hex."""
    t = str(texto).strip()
    if len(t) > 40 or not _MONTO.match(t):
        raise RatesError(f"el monto debe ser un número positivo como 200 o 1,000.50 (recibí «{_limpio(t, 40)}»)", 64)
    v = float(t.replace(",", ""))
    if v > MAX_MONTO:
        raise RatesError(f"el monto máximo es {MAX_MONTO:,.0f}", 64)
    return v


def parse_moneda(texto: str) -> str:
    m = str(texto).strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", m):
        raise RatesError(f"la moneda es un código de 3 letras como MXN (recibí «{_limpio(texto, 20)}»)", 64)
    if m not in MONEDAS:
        raise RatesError(f"moneda {m} no soportada; hay: {' '.join(MONEDAS)}", 4)
    return m


# ── Red ─────────────────────────────────────────────────────────────────
class _SinRedirecciones(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise RatesError(f"{urllib.parse.urlsplit(req.full_url).netloc} redirigió a otro lado; no se sigue")


_abrir = urllib.request.build_opener(_SinRedirecciones()).open


def _get(url: str, headers: dict | None = None, intentos: int = 3) -> str:
    u = urllib.parse.urlsplit(url)
    if u.scheme != "https" or u.hostname not in HOSTS:
        raise RatesError(f"URL fuera de las fuentes permitidas: {u.scheme}://{u.hostname}")
    ultimo = None
    for i in range(intentos):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, **(headers or {})})
            with _abrir(req, timeout=30) as r:
                cuerpo = r.read(MAX_BYTES + 1)
            if len(cuerpo) > MAX_BYTES:
                raise RatesError(f"{u.hostname} respondió más de {MAX_BYTES // 1_000_000} MB")
            try:
                return cuerpo.decode("utf-8-sig")
            except UnicodeDecodeError:
                raise RatesError(f"{u.hostname} no respondió en UTF-8") from None
        except urllib.error.HTTPError as exc:
            ultimo = f"HTTP {exc.code}"
            if exc.code in (400, 401, 403, 404):
                break
        except (urllib.error.URLError, socket.timeout, OSError) as exc:  # socket.timeout ≠ TimeoutError en 3.9
            ultimo = _limpio(getattr(exc, "reason", exc), 120)
        if i + 1 < intentos:
            time.sleep(2 * (i + 1))
    raise RatesError(f"{u.hostname} no respondió ({ultimo})")


def _leer(fuente: str, parser, *args):
    """Aplica un parser; una respuesta con otra forma es error de la fuente, no un traceback."""
    try:
        return parser(*args)
    except RatesError:
        raise
    except (ValueError, KeyError, IndexError, TypeError, AttributeError, StopIteration) as exc:
        raise RatesError(f"{fuente} respondió en un formato inesperado ({type(exc).__name__})") from None


def _num(s) -> float | None:
    """Número finito y positivo, o None («-», «ND», «.», «N/E», vacío, nan, inf…)."""
    try:
        v = float(str(s).replace(",", "").strip())
    except ValueError:
        return None
    return v if math.isfinite(v) and v > 0 else None


def _fecha(s: str) -> str:
    s = str(s)[:10]
    if not _FECHA.match(s):
        raise ValueError(f"fecha inválida {s!r}")
    date.fromisoformat(s)  # 2026-02-30 → ValueError
    return s


# ── Parsers puros (texto → valores); se prueban sin red ─────────────────
def parse_bls(texto: str) -> dict[str, float]:
    d = json.loads(texto)
    if d.get("status") != "REQUEST_SUCCEEDED":
        raise RatesError(_limpio(f"BLS: {d.get('status')} {' '.join(d.get('message') or [])}".strip()))
    # BLS publica "-" en meses sin recolección (p. ej. oct 2025): se saltan.
    out = {}
    for x in d["Results"]["series"][0]["data"]:
        mes = f"{x['year']}-{str(x['period'])[1:]}"
        if str(x["period"]).startswith("M") and x["period"] != "M13" and _MES.match(mes) and (v := _num(x["value"])):
            out[mes] = v
    return out


def parse_fred(texto: str) -> dict[str, float]:
    """CSV de FRED: observation_date,CPIAUCNS. FRED marca con «.» los meses sin dato."""
    filas = list(csv.reader(io.StringIO(texto)))
    if not filas or len(filas[0]) < 2 or filas[0][1] != "CPIAUCNS":
        raise ValueError("FRED: cabecera inesperada")
    return {_fecha(r[0])[:7]: v for r in filas[1:] if len(r) >= 2 and (v := _num(r[1]))}


def parse_bce(texto: str) -> list[tuple[str, float]]:
    return [(_fecha(r["TIME_PERIOD"]), 1 / v) for r in csv.DictReader(io.StringIO(texto)) if (v := _num(r["OBS_VALUE"]))]


def parse_boe(texto: str) -> list[tuple[str, float]]:
    out = []
    for r in list(csv.reader(io.StringIO(texto)))[1:]:
        if len(r) >= 2 and (v := _num(r[1])):
            out.append((datetime.strptime(r[0].strip(), "%d %b %Y").date().isoformat(), 1 / v))
    return out


def parse_h10(texto: str, moneda: str) -> list[tuple[str, float]]:
    rows = list(csv.reader(io.StringIO(texto)))
    cab = next(i for i, r in enumerate(rows) if r and r[0] == "Time Period")
    out = []
    for j, code in enumerate(rows[cab]):
        if H10.get(code, (None,))[0] == moneda:
            inv = H10[code][1]
            out = [(_fecha(r[0]), 1 / v if inv else v) for r in rows[cab + 1:] if j < len(r) and (v := _num(r[j]))]
    return out


def parse_trm(texto: str) -> list[tuple[str, float]]:
    return [(_fecha(x["vigenciadesde"]), v) for x in json.loads(texto) if (v := _num(x["valor"]))]


def parse_banxico(texto: str) -> list[tuple[str, float]]:
    datos = json.loads(texto)["bmx"]["series"][0].get("datos") or []
    return [(_fecha(f"{d['fecha'][6:]}-{d['fecha'][3:5]}-{d['fecha'][:2]}"), v) for d in datos if (v := _num(d["dato"]))]


# ── Validación de lo que dicen las fuentes ──────────────────────────────
def validar_tipo_de_cambio(moneda: str, fecha: str, valor: float, fuente: str, hoy: date | None = None) -> list[str]:
    """Error si el dato es imposible o demasiado viejo; devuelve avisos si sólo es viejo."""
    hoy = hoy or date.today()
    lo, hi = BANDAS[moneda]
    if not lo <= valor <= hi:
        raise RatesError(f"{fuente} dio {valor:g} {moneda}/USD, fuera de la banda posible {lo}–{hi}; no se usa")
    dias = (hoy - date.fromisoformat(fecha)).days
    if dias < -1:
        raise RatesError(f"{fuente} dio un tipo de cambio con fecha futura ({fecha}); no se usa")
    if dias > DIAS_ERROR:
        raise RatesError(f"el último tipo de cambio de {fuente} es del {fecha} ({dias} días); demasiado viejo")
    return [f"el tipo de cambio es del {fecha} ({dias} días)"] if dias > DIAS_AVISO else []


def validar_cpi(serie: dict[str, float], fuente: str, hoy: date | None = None) -> tuple[str, float, list[str]]:
    """(mes, valor, avisos) del último CPI, comprobando la base contra CPI_BASE."""
    hoy = hoy or date.today()
    base = serie.get(EPOCA_CPI)
    if base is None:
        raise RatesError(f"{fuente}: sin CPI de enero 2025")
    if abs(base / CPI_BASE - 1) > 1e-4:
        raise RatesError(f"{fuente} dice que el CPI de enero 2025 es {base}; el publicado es {CPI_BASE}. No se usa")
    mes = max(serie)
    ultimo = serie[mes]
    y, m = map(int, mes.split("-"))
    meses = (hoy.year - y) * 12 + hoy.month - m
    if meses < 0:
        raise RatesError(f"{fuente} dio un CPI de un mes futuro ({mes}); no se usa")
    if not 0.5 <= ultimo / CPI_BASE <= 3:
        raise RatesError(f"{fuente} dio un CPI de {ultimo} para {mes}; imposible frente a {CPI_BASE}")
    if meses > MESES_ERROR_CPI:
        raise RatesError(f"el último CPI de {fuente} es de {mes}; demasiado viejo")
    return mes, ultimo, ([f"el último CPI publicado es de {mes}"] if meses > MESES_AVISO_CPI else [])


# ── Descargas ───────────────────────────────────────────────────────────
def _h10(moneda: str):
    q = urllib.parse.urlencode({"rel": "H10", "series": "60f32914ab61dfab590e0e470153e3ae", "lastobs": 15, "from": "",
                                "to": "", "filetype": "csv", "label": "include", "layout": "seriescolumn"})
    fuente = "Reserva Federal H.10"
    return _leer(fuente, parse_h10, _get(f"https://www.federalreserve.gov/datadownload/Output.aspx?{q}"), moneda), fuente


def _tipo_de_cambio(moneda: str) -> tuple[str, float, str, list[str]]:
    """(fecha, unidades por USD, fuente, avisos) — último dato publicado y validado."""
    hoy = date.today()
    desde = hoy - timedelta(days=14)
    avisos: list[str] = []
    if moneda == "MXN" and (tok := os.environ.get("BANXICO_TOKEN", "").strip()):
        try:
            url = f"https://www.banxico.org.mx/SieAPIRest/service/v1/series/SF43718/datos/{desde}/{hoy}"
            fuente = "Banxico FIX"
            obs = _leer(fuente, parse_banxico, _get(url, {"Bmx-Token": tok, "Accept": "application/json"}))
            if not obs:
                raise RatesError("Banxico no devolvió datos")
        except RatesError as e:  # el mensaje nunca incluye el token: va en un encabezado
            avisos.append(f"Banxico falló ({e}); se usa el H.10")
            obs, fuente = _h10(moneda)
    elif moneda == "EUR":
        q = urllib.parse.urlencode({"startPeriod": desde, "format": "csvdata", "detail": "dataonly"})
        fuente = "BCE"
        obs = _leer(fuente, parse_bce, _get(f"https://data-api.ecb.europa.eu/service/data/EXR/D.USD.EUR.SP00.A?{q}"))
    elif moneda == "GBP":
        q = urllib.parse.urlencode({"csv.x": "yes", "Datefrom": desde.strftime("%d/%b/%Y"), "Dateto": "now",
                                    "SeriesCodes": "XUDLUSS", "CSVF": "TN", "UsingCodes": "Y", "VPD": "Y", "VFD": "N"})
        fuente = "Banco de Inglaterra"
        obs = _leer(fuente, parse_boe, _get(f"https://www.bankofengland.co.uk/boeapps/database/_iadb-fromshowcolumns.asp?{q}"))
    elif moneda == "COP":
        q = urllib.parse.urlencode({"$order": "vigenciadesde DESC", "$limit": 5})
        fuente = "Banco de la República (TRM)"
        obs = _leer(fuente, parse_trm, _get(f"https://www.datos.gov.co/resource/32sa-8pi3.json?{q}"))
    else:
        obs, fuente = _h10(moneda)
    if not obs:
        raise RatesError(f"{fuente} no devolvió datos de {moneda}")
    fecha, valor = max(obs)
    return fecha, valor, fuente, avisos + validar_tipo_de_cambio(moneda, fecha, valor, fuente)


def _cpi() -> tuple[float, str, float, str, list[str]]:
    """(CPI de ene 2025, mes del último CPI, último CPI, fuente, avisos).

    CPI-U sin ajuste estacional. Primero FRED (St. Louis Fed, sin límite ni llave);
    si falla, la API pública del BLS (sin llave, ~25 consultas diarias por IP)."""
    intentos = (
        ("FRED CPIAUCNS", lambda: _leer("FRED", parse_fred,
                                        _get("https://fred.stlouisfed.org/graph/fredgraph.csv?id=CPIAUCNS&cosd=2025-01-01"))),
        ("BLS CUUR0000SA0", lambda: _leer("BLS", parse_bls, _get(
            f"https://api.bls.gov/publicAPI/v1/timeseries/data/CUUR0000SA0?startyear=2025&endyear={date.today().year}"))),
    )
    errores = []
    for fuente, leer in intentos:
        try:
            serie = leer()
            mes, ultimo, avisos = validar_cpi(serie, fuente)
            return serie[EPOCA_CPI], mes, ultimo, fuente, avisos
        except RatesError as e:
            errores.append(str(e))
    raise RatesError("no hay CPI de EE. UU.: " + " | ".join(errores))


def convertir(monto: float, moneda: str) -> dict:
    """Monto nominal → JCM, con todo lo necesario para auditar el resultado."""
    if isinstance(monto, bool) or not isinstance(monto, (int, float)) or not math.isfinite(monto) \
            or monto < 0 or monto > MAX_MONTO:
        raise RatesError(f"monto inválido: {_limpio(monto, 40)}", 64)
    m = parse_moneda(moneda)
    base, mes, ultimo, fuente_cpi, avisos = _cpi()
    deflactor = base / ultimo
    if m == "USD":
        fecha, por_usd, fuente = date.today().isoformat(), 1.0, "—"
    else:
        fecha, por_usd, fuente, av = _tipo_de_cambio(m)
        avisos = avisos + av
    por_unidad = deflactor / por_usd
    return {
        "monto": float(monto), "moneda": m, "jcm": monto * por_unidad, "jcm_por_unidad": por_unidad,
        "tipo_de_cambio": {"por_usd": por_usd, "fecha": fecha, "fuente": fuente},
        "cpi_us": {"base": {"mes": EPOCA_CPI, "valor": base}, "usado": {"mes": mes, "valor": ultimo}, "fuente": fuente_cpi},
        "avisos": avisos,
        "powered_by": POWERED_BY,
    }
