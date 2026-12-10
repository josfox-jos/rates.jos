# JFX rates.jos

Cualquier monto en **JCM** (JOSFOX Constant Money) con datos oficiales de bancos centrales.

> 1 JCM = el poder de compra de 1.00 USD el 1 de enero de 2025.

## Usarlo

**Node 18+** (npm), sin instalar:

```
npx github:josfox-jos/rates.jos 200 MXN
```

**Go 1.21+**, sin instalar:

```
go run github.com/josfox-jos/rates.jos/cmd/ratesjos@latest 200 MXN
```

o instalado, para tenerlo como `ratesjos` (y con los códigos de salida reales; `go run` los reporta como 1):

```
go install github.com/josfox-jos/rates.jos/cmd/ratesjos@latest
ratesjos 200 MXN
```

**Python 3.9+** con pip:

```
pip install git+https://github.com/josfox-jos/rates.jos
python -m ratesjos 200 MXN
```

o sin instalar, con [uv](https://docs.astral.sh/uv/):

```
uvx --from git+https://github.com/josfox-jos/rates.jos ratesjos 200 MXN
```

Los tres clientes usan las mismas fuentes, la misma fórmula y las mismas defensas, y dan el
mismo número.

```
200.00 MXN = 9.53 JCM
  tipo de cambio 19.7440 MXN/USD · Reserva Federal H.10 · 2026-12-04
  CPI-US 2026-10 337.511 vs 2025-01 317.671 · FRED CPIAUCNS
  JFX rates.jos · Powered by .jos — #JOSFOX.AI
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

`0` ok · `4` moneda no soportada · `5` fuente no disponible o dato inválido · `64` uso incorrecto

Los avisos (dato viejo, Banxico cayó al H.10) van a stderr; `--json` los trae en `avisos`.

## Qué no deja pasar

Un número sale sólo si cada dato pasó estas revisiones; si no, código 5 y la razón.

- **Red:** sólo HTTPS a los hosts oficiales de la tabla, sin seguir redirecciones (el
  `BANXICO_TOKEN` no sale de banxico.org.mx), respuestas de 2 MB como máximo, 30 s por intento.
- **Tipo de cambio:** número finito y positivo, fecha real y no futura, dentro de una banda
  posible por moneda (atrapa un dato invertido o en otra escala). Más de 10 días: aviso;
  más de 45: error.
- **CPI:** el de enero 2025 debe ser 317.671, el publicado (la serie sin ajuste no se revisa);
  ningún mes futuro ni escala rota. Más de 3 meses: aviso; más de 9: error.
- **Entrada:** el monto es `200`, `1,000.50` o `0.5`; nada de `nan`, `inf`, negativos,
  exponentes ni hex. Tope 10¹⁵. Opciones desconocidas: código 64.
- **Fallas:** una respuesta malformada es código 5, nunca un stack trace. Si Banxico falla
  se usa el H.10 y se avisa.

Los tres clientes comparten constantes y casos de prueba (`tests/casos_monto.json`); las
pruebas de Python fallan si el cliente Node se separa, y las de Go si Go se separa de Python.

## Como biblioteca (Node)

Para un servicio que necesita la tasa sola, sin CPI ni JCM:

```js
import { tipoDeCambio, tipoDeCambioFiscal } from 'ratesjos';
await tipoDeCambio('MXN');       // { fecha, por_usd, fuente, avisos } — las mismas fuentes y defensas de arriba
await tipoDeCambioFiscal();      // MXN «para pagos» del DOF: { para_pagos, fecha_fix, publicado_dof, por_usd, fuente, avisos }
```

La fiscal sale **sólo** de Banxico: el FIX se determina un día hábil, se publica en el DOF el siguiente
y rige «para pagos» el día después de publicado, así que el de hoy es el penúltimo FIX anterior a hoy.
Sin `BANXICO_TOKEN` o sin respuesta de Banxico es código 5; nunca cae al H.10.

## Desarrollo

```
npm test                                  # Node, sin red
python -m unittest discover -s tests      # Python, sin red
go test ./...                             # Go, sin red
```

Sin dependencias en los tres: Node 18+ (`bin/ratesjos.mjs`), Python 3.9+ (`src/ratesjos`) y Go 1.21+ (`cmd/ratesjos`). Apache-2.0.

Powered by .jos — #JOSFOX.AI
