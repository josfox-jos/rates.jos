"""Pruebas sin red:  python -m unittest discover -s tests"""
import contextlib
import io
import json
import re
import sys
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "src"))
import ratesjos as R  # noqa: E402
from ratesjos import cli  # noqa: E402

CASOS = json.loads((RAIZ / "tests" / "casos_monto.json").read_text(encoding="utf-8"))
HOY = date(2026, 12, 9)

BLS = json.dumps({"status": "REQUEST_SUCCEEDED", "Results": {"series": [{"data": [
    {"year": "2026", "period": "M10", "value": "337.511"}, {"year": "2025", "period": "M01", "value": "317.671"},
    {"year": "2025", "period": "M13", "value": "320.0"},
    {"year": "2025", "period": "M10", "value": "-"}]}]}})
H10 = ('"Series Description","Euro","Mexican Peso"\n"Time Period","RXI$US_N.B.EU","RXI_N.B.MX"\n'
       '2026-12-03,1.0819,19.6940\n2026-12-04,1.0841,19.7440\n2026-12-05,ND,ND\n')


class Parsers(unittest.TestCase):
    def test_fred_salta_meses_sin_dato(self):
        t = "observation_date,CPIAUCNS\n2025-01-01,317.671\n2025-10-01,.\n2026-10-01,337.511\n"
        self.assertEqual(R.parse_fred(t), {"2025-01": 317.671, "2026-10": 337.511})

    def test_bls(self):
        self.assertEqual(R.parse_bls(BLS), {"2026-10": 337.511, "2025-01": 317.671})

    def test_h10_sentido_y_ND(self):
        self.assertEqual(max(R.parse_h10(H10, "MXN")), ("2026-12-04", 19.744))
        self.assertAlmostEqual(max(R.parse_h10(H10, "EUR"))[1], 1 / 1.0841)

    def test_bce_boe_trm_banxico(self):
        self.assertAlmostEqual(R.parse_bce("TIME_PERIOD,OBS_VALUE\n2026-12-09,1.088\n")[0][1], 1 / 1.088)
        self.assertEqual(R.parse_boe("DATE,XUDLUSS\n08 Dec 2026,1.3012\n")[0][0], "2026-12-08")
        self.assertEqual(R.parse_trm('[{"valor":"3486.37","vigenciadesde":"2026-12-10T00:00:00.000"}]'), [("2026-12-10", 3486.37)])
        bx = '{"bmx":{"series":[{"datos":[{"fecha":"09/12/2026","dato":"19.7590"},{"fecha":"10/12/2026","dato":"N/E"}]}]}}'
        self.assertEqual(R.parse_banxico(bx), [("2026-12-09", 19.759)])


class DatosHostiles(unittest.TestCase):
    """Una fuente rota o manipulada nunca produce un número: produce código 5."""

    def test_num_rechaza_infinito_y_nan(self):
        for s in ("inf", "Infinity", "nan", "-1", "0", "", "ND", "."):
            self.assertIsNone(R._num(s), s)

    def test_fecha_imposible(self):
        with self.assertRaises(ValueError):
            R.parse_trm('[{"valor":"3486.37","vigenciadesde":"2026-02-30T00:00:00"}]')
        with self.assertRaises(ValueError):
            R.parse_h10('"Time Period","RXI_N.B.MX"\n\x1b[31m,19.7\n', "MXN")

    def test_respuestas_malformadas_son_codigo_5(self):
        casos = [(R.parse_bls, "<html>caído</html>"), (R.parse_trm, '{"error":"x"}'), (R.parse_banxico, "{}"),
                 (R.parse_h10, "sin cabecera"), (R.parse_fred, "otra,cosa\n1,2\n"), (R.parse_bce, "A,B\n1,2\n")]
        for parser, texto in casos:
            args = (texto, "MXN") if parser is R.parse_h10 else (texto,)
            with self.assertRaises(R.RatesError) as e:
                R._leer("fuente", parser, *args)
            self.assertEqual(e.exception.codigo, 5, parser.__name__)

    def test_mensaje_de_fuente_sin_escapes(self):
        t = json.dumps({"status": "REQUEST_NOT_PROCESSED", "message": ["\x1b]0;hack\x07 límite"]})
        with self.assertRaises(R.RatesError) as e:
            R.parse_bls(t)
        self.assertNotIn("\x1b", str(e.exception))

    def test_tipo_de_cambio_fuera_de_banda(self):
        with self.assertRaises(R.RatesError):
            R.validar_tipo_de_cambio("MXN", "2026-12-04", 1 / 19.744, "H.10", HOY)  # invertido
        with self.assertRaises(R.RatesError):
            R.validar_tipo_de_cambio("COP", "2026-12-04", 3.48637, "TRM", HOY)      # en miles

    def test_antiguedad_del_tipo_de_cambio(self):
        self.assertEqual(R.validar_tipo_de_cambio("MXN", "2026-12-04", 19.744, "H.10", HOY), [])
        self.assertEqual(len(R.validar_tipo_de_cambio("MXN", "2026-11-20", 19.744, "H.10", HOY)), 1)
        with self.assertRaises(R.RatesError):
            R.validar_tipo_de_cambio("MXN", "2026-09-01", 19.744, "H.10", HOY)
        with self.assertRaises(R.RatesError):
            R.validar_tipo_de_cambio("MXN", "2027-01-01", 19.744, "H.10", HOY)

    def test_cpi_base_fija(self):
        bueno = {"2025-01": 317.671, "2026-10": 337.511}
        self.assertEqual(R.validar_cpi(bueno, "FRED", HOY), ("2026-10", 337.511, []))
        for malo in ({"2025-01": 300.0, "2026-10": 337.511},     # base alterada
                     {"2026-10": 337.511},                       # sin base
                     {"2025-01": 317.671, "2027-03": 340.0},     # mes futuro
                     {"2025-01": 317.671, "2026-10": 3375.11},   # escala rota
                     {"2025-01": 317.671, "2026-01": 330.0}):    # 11 meses de viejo
            with self.assertRaises(R.RatesError, msg=str(malo)):
                R.validar_cpi(malo, "FRED", HOY)
        self.assertEqual(len(R.validar_cpi({"2025-01": 317.671, "2026-07": 335.0}, "FRED", HOY)[2]), 1)


class Red(unittest.TestCase):
    def test_solo_https_a_hosts_fijos(self):
        for url in ("http://fred.stlouisfed.org/x", "https://evil.example/x", "https://fred.stlouisfed.org.evil.example/x",
                    "file:///etc/passwd"):
            with self.assertRaises(R.RatesError, msg=url):
                R._get(url)

    def test_no_sigue_redirecciones(self):
        req = mock.Mock(full_url="https://www.banxico.org.mx/x")
        with self.assertRaises(R.RatesError):
            R._SinRedirecciones().redirect_request(req, None, 302, "Found", {}, "https://evil.example/")

    def test_respuesta_gigante(self):
        resp = mock.MagicMock()
        resp.__enter__.return_value.read.return_value = b"x" * (R.MAX_BYTES + 1)
        with mock.patch.object(R, "_abrir", return_value=resp), self.assertRaises(R.RatesError):
            R._get("https://fred.stlouisfed.org/x")

    def test_banxico_cae_al_h10_sin_filtrar_el_token(self):
        def falso_get(url, headers=None):
            if "banxico" in url:
                raise R.RatesError("www.banxico.org.mx no respondió (HTTP 401)")
            return H10
        with mock.patch.dict("os.environ", {"BANXICO_TOKEN": "secreto123"}), \
             mock.patch.object(R, "_get", side_effect=falso_get), \
             mock.patch.object(R, "validar_tipo_de_cambio", return_value=[]):
            fecha, valor, fuente, avisos = R._tipo_de_cambio("MXN")
        self.assertEqual((fecha, valor, fuente), ("2026-12-04", 19.744, "Reserva Federal H.10"))
        self.assertIn("Banxico falló", avisos[0])
        self.assertNotIn("secreto123", " ".join(avisos))


class Entrada(unittest.TestCase):
    def test_montos_compartidos(self):
        for texto, esperado in CASOS["validos"].items():
            self.assertEqual(R.parse_monto(texto), esperado, texto)
        for texto in CASOS["invalidos"]:
            with self.assertRaises(R.RatesError, msg=repr(texto)) as e:
                R.parse_monto(texto)
            self.assertEqual(e.exception.codigo, 64)

    def test_moneda(self):
        self.assertEqual(R.parse_moneda(" mxn "), "MXN")
        self.assertEqual(self._codigo(lambda: R.parse_moneda("XYZ")), 4)
        for m in ("MX", "MXNN", "M1N", "", "\x1b[0m"):
            self.assertEqual(self._codigo(lambda m=m: R.parse_moneda(m)), 64, repr(m))

    def test_convertir_rechaza_montos_raros(self):
        for monto in (float("nan"), float("inf"), -1, True, "200", 1e16):
            self.assertEqual(self._codigo(lambda m=monto: R.convertir(m, "USD")), 64, repr(monto))

    @staticmethod
    def _codigo(f):
        try:
            f()
        except R.RatesError as e:
            return e.codigo
        return 0


class Cli(unittest.TestCase):
    def correr(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                codigo = cli.main(list(argv))
            except SystemExit as e:
                codigo = e.code
        return codigo, out.getvalue(), err.getvalue()

    def test_codigos(self):
        self.assertEqual(self.correr("nan", "MXN")[0], 64)
        self.assertEqual(self.correr("200")[0], 64)
        self.assertEqual(self.correr("200", "MXN", "--jsno")[0], 64)
        self.assertEqual(self.correr("1", "XYZ")[0], 4)

    def test_error_interno_sin_traceback(self):
        with mock.patch.object(cli, "convertir", side_effect=KeyError("x")):
            codigo, _, err = self.correr("200", "MXN")
        self.assertEqual(codigo, 5)
        self.assertNotIn("Traceback", err)

    def test_avisos_a_stderr_y_json_limpio(self):
        r = {"monto": 1.0, "moneda": "USD", "jcm": 0.94, "jcm_por_unidad": 0.94, "avisos": ["dato viejo"],
             "tipo_de_cambio": {}, "cpi_us": {}, "powered_by": R.POWERED_BY}
        with mock.patch.object(cli, "convertir", return_value=r):
            codigo, out, err = self.correr("1", "USD", "--json")
        self.assertEqual((codigo, json.loads(out)["jcm"]), (0, 0.94))
        self.assertIn("aviso: dato viejo", err)


class Convertir(unittest.TestCase):
    def test_200_mxn(self):
        with mock.patch.object(R, "_cpi", return_value=(317.671, "2026-10", 337.511, "FRED CPIAUCNS", [])), \
             mock.patch.object(R, "_tipo_de_cambio", return_value=("2026-12-04", 19.744, "Reserva Federal H.10", [])):
            r = R.convertir(200, "mxn")
        self.assertAlmostEqual(r["jcm"], 200 / 19.744 * 317.671 / 337.511)
        self.assertEqual(r["avisos"], [])

    def test_un_dolar_en_la_epoca_es_un_jcm(self):
        with mock.patch.object(R, "_cpi", return_value=(317.671, "2025-01", 317.671, "FRED CPIAUCNS", [])):
            self.assertEqual(R.convertir(1, "USD")["jcm"], 1.0)


class Paridad(unittest.TestCase):
    """El cliente Node debe usar las mismas constantes que este."""
    JS = (RAIZ / "bin" / "ratesjos.mjs").read_text(encoding="utf-8")

    def _js(self, patron):
        m = re.search(patron, self.JS, re.M)
        self.assertIsNotNone(m, patron)
        return m.group(1)

    def test_bandas(self):
        self.assertEqual(json.loads(self._js(r"^export const BANDAS = (\{.*\});$")), R.BANDAS)

    def test_constantes(self):
        self.assertEqual(float(self._js(r"^export const CPI_BASE = ([\d.]+);")), R.CPI_BASE)
        self.assertEqual(float(self._js(r"^export const MAX_MONTO = ([\de.]+);")), R.MAX_MONTO)
        self.assertEqual(self._js(r"^const RE_MONTO = /(.*)/;$"), R._MONTO.pattern)
        self.assertEqual(self._js(r"^export const VERSION = '([\d.]+)';"), R.__version__)

    def test_hosts(self):
        bloque = self._js(r"const HOSTS = new Set\(\[([^\]]*)\]\);")
        self.assertEqual(set(re.findall(r"'([a-z0-9.-]+)'", bloque)), R.HOSTS)


if __name__ == "__main__":
    unittest.main()
