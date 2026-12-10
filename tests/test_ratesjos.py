"""Pruebas sin red:  python -m unittest discover -s tests"""
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import ratesjos as R  # noqa: E402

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


class Convertir(unittest.TestCase):
    def test_200_mxn(self):
        with mock.patch.object(R, "_cpi", return_value=(317.671, "2026-10", 337.511, "FRED CPIAUCNS")), \
             mock.patch.object(R, "_tipo_de_cambio", return_value=("2026-12-04", 19.744, "Reserva Federal H.10")):
            r = R.convertir(200, "mxn")
        self.assertAlmostEqual(r["jcm"], 200 / 19.744 * 317.671 / 337.511)

    def test_un_dolar_en_la_epoca_es_un_jcm(self):
        with mock.patch.object(R, "_cpi", return_value=(317.671, "2025-01", 317.671, "FRED CPIAUCNS")):
            self.assertEqual(R.convertir(1, "USD")["jcm"], 1.0)

    def test_moneda_no_soportada(self):
        with self.assertRaises(R.RatesError) as e:
            R.convertir(1, "XYZ")
        self.assertEqual(e.exception.codigo, 4)


if __name__ == "__main__":
    unittest.main()
