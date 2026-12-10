# JFX rates.jos

Cualquier monto en **JCM** (JOSFOX Constant Money) con datos oficiales de bancos centrales.

> 1 JCM = el poder de compra de 1.00 USD el 1 de enero de 2025.

## Usarlo (sin instalar nada)

Con Node 18+:

```
npx github:josfox-jos/rates.jos 200 MXN
```

Con Python (requiere [uv](https://docs.astral.sh/uv/)):

```
uvx --from git+https://github.com/josfox-jos/rates.jos ratesjos 200 MXN
```

Los dos clientes usan las mismas fuentes y la misma fórmula, y dan el mismo número.

```
200.00 MXN = 9.52 JCM
  tipo de cambio 19.7440 MXN/USD · Reserva Federal H.10 · 2026-12-04
  CPI-US 2026-10 337.511 vs 2025-01 317.671 · FRED CPIAUCNS
  Powered by .jos — #JOSFOX.AI
```

`--json` para máquinas, `--monedas` para la lista.

## De dónde sale cada número

Cada consulta va directo a la fuente oficial; no hay servidor intermedio ni llaves.

| Moneda | Fuente |
|---|---|
| EUR | Banco Central Europeo |
| GBP | Banco de Inglaterra |
| COP | Banco de la República (TRM, datos.gov.co) |
| MXN, CNY, CAD, JPY, BRL, INR, KRW, CHF, AUD | Reserva Federal, H.10 (MXN por Banxico si defines `BANXICO_TOKEN`) |
| Inflación de EE. UU. | CPI-U: FRED (St. Louis Fed); si falla, API pública del BLS |

`jcm = monto / (moneda por USD) × CPI(ene 2025) / CPI(último mes publicado)`

El H.10 del Fed sale una vez a la semana; el CPI, una vez al mes. El resultado dice
de qué fecha es cada dato.

## Códigos de salida

`0` ok · `4` moneda no soportada · `5` fuente no disponible · `64` uso incorrecto

## Desarrollo

```
npm test                                  # Node, sin red
python -m unittest discover -s tests      # Python, sin red
```

Sin dependencias en los dos: Node 18+ (`bin/ratesjos.mjs`) y Python 3.9+ (`src/ratesjos`). Apache-2.0.

Powered by .jos — #JOSFOX.AI
