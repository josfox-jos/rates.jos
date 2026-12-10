"""ratesjos <monto> <moneda>      ej.  ratesjos 200 MXN
   ratesjos --monedas
Opciones: --json

Códigos de salida: 0 listo · 4 moneda no soportada · 5 fuente no disponible o dato inválido · 64 uso"""
from __future__ import annotations

import argparse
import json
import sys

from . import MONEDAS, NOMBRE, RatesError, __version__, _limpio, convertir, parse_monto


class _Parser(argparse.ArgumentParser):
    def error(self, message):  # argparse sale con 2; aquí el uso incorrecto es 64
        self.print_usage(sys.stderr)
        print(f"ratesjos: {_limpio(message)}", file=sys.stderr)
        sys.exit(64)


def main(argv: list[str] | None = None) -> int:
    for f in (sys.stdout, sys.stderr):
        if hasattr(f, "reconfigure"):
            f.reconfigure(encoding="utf-8")
    ap = _Parser(prog="ratesjos", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("monto", nargs="?")
    ap.add_argument("moneda", nargs="?")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--monedas", action="store_true")
    ap.add_argument("--version", action="version", version=f"{NOMBRE} {__version__}")
    a = ap.parse_args(argv)

    if a.monedas:
        print(" ".join(MONEDAS))
        return 0
    if not (a.monto and a.moneda):
        ap.print_usage(sys.stderr)
        return 64
    try:
        r = convertir(parse_monto(a.monto), a.moneda)
    except RatesError as e:
        print(f"ratesjos: {e}", file=sys.stderr)
        return e.codigo
    except KeyboardInterrupt:
        return 130
    except Exception as e:  # última red: nunca un traceback al usuario
        print(f"ratesjos: error interno ({type(e).__name__}); repórtalo en github.com/josfox-jos/rates.jos", file=sys.stderr)
        return 5

    for aviso in r["avisos"]:
        print(f"ratesjos: aviso: {aviso}", file=sys.stderr)
    if a.json:
        print(json.dumps(r, ensure_ascii=False))
        return 0
    t, c = r["tipo_de_cambio"], r["cpi_us"]
    print(f"{r['monto']:,.2f} {r['moneda']} = {r['jcm']:,.2f} JCM")
    if r["moneda"] != "USD":
        print(f"  tipo de cambio {t['por_usd']:,.4f} {r['moneda']}/USD · {t['fuente']} · {t['fecha']}")
    print(f"  CPI-US {c['usado']['mes']} {c['usado']['valor']} vs {c['base']['mes']} {c['base']['valor']} · {c['fuente']}")
    print(f"  {NOMBRE} · {r['powered_by']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
