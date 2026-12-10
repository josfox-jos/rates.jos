"""JSFX rates.jos — montos en JCM (JOSFOX Constant Money). Sólo biblioteca estándar.

    1 JCM = el poder de compra de 1.00 USD el 1 de enero de 2025.

    jcm_por_unidad(X) = (1 / X_por_USD) × CPI_US(ene 2025) / CPI_US(último mes publicado)

Cada consulta va directo a la fuente oficial de esa moneda (sin llaves):
    USD          CPI-U de EE. UU.: FRED (CPIAUCNS), respaldo BLS
    EUR          Banco Central Europeo
    GBP          Banco de Inglaterra (XUDLUSS)
    COP          Banco de la República, TRM (datos.gov.co)
    MXN y otras  Reserva Federal, H.10   (MXN por Banxico si hay BANXICO_TOKEN)

    >>> import ratesjos
    >>> ratesjos.convertir(200, "MXN")["jcm"]
"""
from __future__ import annotations

import csv
import io
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta

__version__ = "0.1.1"
NOMBRE = "JSFX rates.jos"
POWERED_BY = "Powered by .jos — #JOSFOX.AI"
EPOCA_CPI = "2025-01"
UA = f"ratesjos/{__version__} (+https://github.com/josfox-jos/rates.jos)"

# Columna del H.10 → (moneda, True si la columna es USD por unidad y hay que invertir)
H10 = {
    "RXI_N.B.MX": ("MXN", False), "RXI$US_N.B.EU": ("EUR", True), "RXI$US_N.B.UK": ("GBP", True),
    "RXI_N.B.CH": ("CNY", False), "RXI_N.B.CA": ("CAD", False), "RXI_N.B.JA": ("JPY", False),
    "RXI_N.B.BZ": ("BRL", False), "RXI_N.B.IN": ("INR", False), "RXI_N.B.KO": ("KRW", False),
    "RXI_N.B.SZ": ("CHF", False), "RXI$US_N.B.AL": ("AUD", True),
}
MONEDAS = sorted({"USD", "EUR", "GBP", "COP", *(m for m, _ in H10.values())})


class RatesError(Exception):
    """Error con código de salida: 4 moneda no soportada, 5 fuente no disponible."""

    def __init__(self, mensaje: str, codigo: int = 5):
        super().__init__(mensaje)
        self.codigo = codigo


def _get(url: str, headers: dict | None = None, intentos: int = 3) -> str:
    ultimo = None
    for i in range(intentos):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, **(headers or {})})
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read().decode("utf-8-sig")
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            ultimo = exc
            if isinstance(exc, urllib.error.HTTPError) and exc.code in (400, 401, 403, 404):
                break
            time.sleep(2 * (i + 1))
    raise RatesError(f"{urllib.parse.urlsplit(url).netloc} no respondió ({ultimo})")


def _num(s) -> float | None:
    try:
        v = float(str(s).replace(",", "").strip())
        return v if v > 0 else None
    except ValueError:
        return None


# ── Parsers puros (texto → valores); se prueban sin red ─────────────────
def parse_bls(texto: str) -> dict[str, float]:
    d = json.loads(texto)
    if d.get("status") != "REQUEST_SUCCEEDED":
        raise RatesError(f"BLS: {d.get('status')} {' '.join(d.get('message') or [])}".strip())
    # BLS publica "-" en meses sin recolección (p. ej. oct 2025): se saltan.
    return {f"{x['year']}-{x['period'][1:]}": v for x in d["Results"]["series"][0]["data"]
            if x["period"].startswith("M") and x["period"] != "M13" and (v := _num(x["value"]))}


def parse_bce(texto: str) -> list[tuple[str, float]]:
    return [(r["TIME_PERIOD"], 1 / v) for r in csv.DictReader(io.StringIO(texto)) if (v := _num(r["OBS_VALUE"]))]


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
            out = [(r[0], 1 / v if inv else v) for r in rows[cab + 1:] if j < len(r) and (v := _num(r[j]))]
    return out


def parse_trm(texto: str) -> list[tuple[str, float]]:
    return [(x["vigenciadesde"][:10], v) for x in json.loads(texto) if (v := _num(x["valor"]))]


def parse_banxico(texto: str) -> list[tuple[str, float]]:
    datos = json.loads(texto)["bmx"]["series"][0].get("datos") or []
    return [(f"{d['fecha'][6:]}-{d['fecha'][3:5]}-{d['fecha'][:2]}", v) for d in datos if (v := _num(d["dato"]))]


# ── Descargas ───────────────────────────────────────────────────────────
def _tipo_de_cambio(moneda: str) -> tuple[str, float, str]:
    """(fecha, unidades por USD, fuente) — último dato publicado."""
    hoy = date.today()
    desde = hoy - timedelta(days=14)
    if moneda == "MXN" and (tok := os.environ.get("BANXICO_TOKEN")):
        url = f"https://www.banxico.org.mx/SieAPIRest/service/v1/series/SF43718/datos/{desde}/{hoy}"
        obs, fuente = parse_banxico(_get(url, {"Bmx-Token": tok, "Accept": "application/json"})), "Banxico FIX"
    elif moneda == "EUR":
        q = urllib.parse.urlencode({"startPeriod": desde, "format": "csvdata", "detail": "dataonly"})
        obs, fuente = parse_bce(_get(f"https://data-api.ecb.europa.eu/service/data/EXR/D.USD.EUR.SP00.A?{q}")), "BCE"
    elif moneda == "GBP":
        q = urllib.parse.urlencode({"csv.x": "yes", "Datefrom": desde.strftime("%d/%b/%Y"), "Dateto": "now",
                                    "SeriesCodes": "XUDLUSS", "CSVF": "TN", "UsingCodes": "Y", "VPD": "Y", "VFD": "N"})
        obs, fuente = parse_boe(_get(f"https://www.bankofengland.co.uk/boeapps/database/_iadb-fromshowcolumns.asp?{q}")), "Banco de Inglaterra"
    elif moneda == "COP":
        q = urllib.parse.urlencode({"$order": "vigenciadesde DESC", "$limit": 5})
        obs, fuente = parse_trm(_get(f"https://www.datos.gov.co/resource/32sa-8pi3.json?{q}")), "Banco de la República (TRM)"
    else:
        q = urllib.parse.urlencode({"rel": "H10", "series": "60f32914ab61dfab590e0e470153e3ae", "lastobs": 15, "from": "",
                                    "to": "", "filetype": "csv", "label": "include", "layout": "seriescolumn"})
        obs, fuente = parse_h10(_get(f"https://www.federalreserve.gov/datadownload/Output.aspx?{q}"), moneda), "Reserva Federal H.10"
    if not obs:
        raise RatesError(f"{fuente} no devolvió datos de {moneda}")
    fecha, valor = max(obs)
    return fecha, valor, fuente


def parse_fred(texto: str) -> dict[str, float]:
    """CSV de FRED: observation_date,CPIAUCNS. FRED marca con «.» los meses sin dato."""
    return {r[0][:7]: v for r in list(csv.reader(io.StringIO(texto)))[1:] if len(r) >= 2 and (v := _num(r[1]))}


def _cpi() -> tuple[float, str, float, str]:
    """(CPI de ene 2025, mes del último CPI, último CPI, fuente).

    CPI-U sin ajuste estacional. Primero FRED (St. Louis Fed, sin límite ni llave);
    si falla, la API pública del BLS (sin llave, ~25 consultas diarias por IP)."""
    intentos = (
        ("FRED CPIAUCNS", lambda: parse_fred(_get("https://fred.stlouisfed.org/graph/fredgraph.csv?id=CPIAUCNS&cosd=2025-01-01"))),
        ("BLS CUUR0000SA0", lambda: parse_bls(_get(
            f"https://api.bls.gov/publicAPI/v1/timeseries/data/CUUR0000SA0?startyear=2025&endyear={date.today().year}"))),
    )
    errores = []
    for fuente, leer in intentos:
        try:
            serie = leer()
            if EPOCA_CPI in serie:
                mes = max(serie)
                return serie[EPOCA_CPI], mes, serie[mes], fuente
            errores.append(f"{fuente}: sin enero 2025")
        except RatesError as e:
            errores.append(str(e))
    raise RatesError("no hay CPI de EE. UU.: " + " | ".join(errores))


def convertir(monto: float, moneda: str) -> dict:
    """Monto nominal → JCM, con todo lo necesario para auditar el resultado."""
    m = moneda.upper()
    if m not in MONEDAS:
        raise RatesError(f"moneda {m} no soportada; hay: {' '.join(MONEDAS)}", 4)
    base, mes, ultimo, fuente_cpi = _cpi()
    deflactor = base / ultimo
    if m == "USD":
        fecha, por_usd, fuente = date.today().isoformat(), 1.0, "—"
    else:
        fecha, por_usd, fuente = _tipo_de_cambio(m)
    por_unidad = deflactor / por_usd
    return {
        "monto": monto, "moneda": m, "jcm": monto * por_unidad, "jcm_por_unidad": por_unidad,
        "tipo_de_cambio": {"por_usd": por_usd, "fecha": fecha, "fuente": fuente},
        "cpi_us": {"base": {"mes": EPOCA_CPI, "valor": base}, "usado": {"mes": mes, "valor": ultimo}, "fuente": fuente_cpi},
        "powered_by": POWERED_BY,
    }
