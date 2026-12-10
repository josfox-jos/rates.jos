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

Los dos clientes comparten constantes y casos de prueba (`tests/casos_monto.json`); las
pruebas de Python fallan si el cliente Node se separa.

## Desarrollo

```
npm test                                  # Node, sin red
python -m unittest discover -s tests      # Python, sin red
```

Sin dependencias en los dos: Node 18+ (`bin/ratesjos.mjs`) y Python 3.9+ (`src/ratesjos`). Apache-2.0.

Powered by .jos — #JOSFOX.AI
