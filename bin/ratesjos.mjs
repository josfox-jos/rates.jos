#!/usr/bin/env node
// JFX rates.jos — montos en JCM. Mismas fuentes, misma fórmula y mismas defensas que el cliente
// Python (src/ratesjos/__init__.py; ahí está explicada cada una).
//   jcm = monto / (moneda por USD) × CPI(ene 2025) / CPI(último mes publicado)
// Sin dependencias: Node 18+ (fetch nativo).
import { realpathSync } from 'node:fs';
import { pathToFileURL } from 'node:url';

export const VERSION = '0.2.0';
export const NOMBRE = 'JFX rates.jos';
export const POWERED_BY = 'Powered by .jos — #JOSFOX.AI';
const EPOCA_CPI = '2025-01';
// CPI-U sin ajuste estacional de enero 2025; el BLS no revisa la serie sin ajustar.
export const CPI_BASE = 317.671;
const UA = `ratesjos/${VERSION} (+https://github.com/josfox-jos/rates.jos)`;

const MAX_BYTES = 2_000_000;
export const MAX_MONTO = 1e15;
const DIAS_AVISO = 10, DIAS_ERROR = 45;
const MESES_AVISO_CPI = 3, MESES_ERROR_CPI = 9;

const HOSTS = new Set([
  'fred.stlouisfed.org', 'api.bls.gov', 'data-api.ecb.europa.eu', 'www.bankofengland.co.uk',
  'www.datos.gov.co', 'www.federalreserve.gov', 'www.banxico.org.mx',
]);

// Columna del H.10 → [moneda, true si la columna es USD por unidad y hay que invertir]
const H10 = {
  'RXI_N.B.MX': ['MXN', false], 'RXI$US_N.B.EU': ['EUR', true], 'RXI$US_N.B.UK': ['GBP', true],
  'RXI_N.B.CH': ['CNY', false], 'RXI_N.B.CA': ['CAD', false], 'RXI_N.B.JA': ['JPY', false],
  'RXI_N.B.BZ': ['BRL', false], 'RXI_N.B.IN': ['INR', false], 'RXI_N.B.KO': ['KRW', false],
  'RXI_N.B.SZ': ['CHF', false], 'RXI$US_N.B.AL': ['AUD', true],
};
export const MONEDAS = [...new Set(['USD', 'EUR', 'GBP', 'COP', ...Object.values(H10).map(([m]) => m)])].sort();

// Misma tabla que BANDAS en src/ratesjos/__init__.py (tests/test_ratesjos.py falla si difieren).
export const BANDAS = {"AUD": [0.8, 3], "BRL": [1.5, 20], "CAD": [0.8, 3], "CHF": [0.4, 2.5], "CNY": [3, 15], "COP": [1000, 12000], "EUR": [0.4, 2], "GBP": [0.3, 1.5], "INR": [30, 250], "JPY": [50, 500], "KRW": [500, 3500], "MXN": [5, 60]};

const RE_MONTO = /^(\d{1,3}(,\d{3})+|\d+)(\.\d+)?$/;
const RE_FECHA = /^\d{4}-\d{2}-\d{2}$/;
const RE_MES = /^\d{4}-\d{2}$/;

export class RatesError extends Error {
  constructor(msg, codigo = 5) { super(msg); this.codigo = codigo; }
}

// Texto de una fuente o del usuario, apto para la terminal: sin controles ni escapes ANSI.
export const limpio = (s, n = 200) => String(s).replace(/[\x00-\x1f\x7f-\x9f]/g, ' ').slice(0, n);

export function parseMonto(texto) {
  const t = String(texto).trim();
  if (t.length > 40 || !RE_MONTO.test(t)) {
    throw new RatesError(`el monto debe ser un número positivo como 200 o 1,000.50 (recibí «${limpio(t, 40)}»)`, 64);
  }
  const v = Number(t.replace(/,/g, ''));
  if (v > MAX_MONTO) throw new RatesError(`el monto máximo es ${MAX_MONTO.toLocaleString('en-US')}`, 64);
  return v;
}

export function parseMoneda(texto) {
  const m = String(texto).trim().toUpperCase();
  if (!/^[A-Z]{3}$/.test(m)) throw new RatesError(`la moneda es un código de 3 letras como MXN (recibí «${limpio(texto, 20)}»)`, 64);
  if (!MONEDAS.includes(m)) throw new RatesError(`moneda ${m} no soportada; hay: ${MONEDAS.join(' ')}`, 4);
  return m;
}

// Número finito y positivo, o null («-», «ND», «.», «N/E», vacío, NaN, Infinity…).
const num = (s) => {
  const t = String(s ?? '').replace(/,/g, '').trim();
  if (!/^[+]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$/.test(t)) return null;
  const v = Number(t); return Number.isFinite(v) && v > 0 ? v : null;
};

function fecha(s) {
  const f = String(s).slice(0, 10);
  if (!RE_FECHA.test(f) || new Date(`${f}T00:00:00Z`).toISOString().slice(0, 10) !== f) throw new TypeError(`fecha inválida ${f}`);
  return f;
}

const hoyLocal = () => { const d = new Date(); return new Date(Date.UTC(d.getFullYear(), d.getMonth(), d.getDate())); };
const iso = (d) => d.toISOString().slice(0, 10);

function csv(texto) {
  const filas = [];
  for (const linea of texto.replace(/^﻿/, '').split(/\r?\n/)) {
    if (!linea) continue;
    const campos = []; let c = '', q = false;
    for (let i = 0; i < linea.length; i++) {
      const ch = linea[i];
      if (q) { if (ch === '"' && linea[i + 1] === '"') { c += '"'; i++; } else if (ch === '"') q = false; else c += ch; }
      else if (ch === '"') q = true; else if (ch === ',') { campos.push(c); c = ''; } else c += ch;
    }
    campos.push(c); filas.push(campos);
  }
  return filas;
}

// ── Red ─────────────────────────────────────────────────────────────────
async function cuerpoAcotado(r, host) {
  if (Number(r.headers.get('content-length')) > MAX_BYTES) throw new RatesError(`${host} respondió más de 2 MB`);
  const partes = []; let total = 0;
  for await (const p of r.body) {
    total += p.length;
    if (total > MAX_BYTES) throw new RatesError(`${host} respondió más de 2 MB`);
    partes.push(p);
  }
  try { return new TextDecoder('utf-8', { fatal: true }).decode(Buffer.concat(partes)); }
  catch { throw new RatesError(`${host} no respondió en UTF-8`); }
}

async function get(url, headers = {}, intentos = 3) {
  const u = new URL(url);
  if (u.protocol !== 'https:' || !HOSTS.has(u.hostname)) throw new RatesError(`URL fuera de las fuentes permitidas: ${u.protocol}//${u.hostname}`);
  let ultimo;
  for (let i = 0; i < intentos; i++) {
    try {
      // redirect: 'manual' — el token de Banxico nunca viaja a otro host
      const r = await fetch(url, { headers: { 'User-Agent': UA, ...headers }, redirect: 'manual', signal: AbortSignal.timeout(30000) });
      if (r.status >= 300 && r.status < 400) throw new RatesError(`${u.hostname} redirigió a otro lado; no se sigue`);
      if (r.ok) return await cuerpoAcotado(r, u.hostname);
      ultimo = `HTTP ${r.status}`;
      if ([400, 401, 403, 404].includes(r.status)) break;
    } catch (e) {
      if (e instanceof RatesError) throw e;
      ultimo = limpio(e.cause?.code || e.name || e.message, 120);
    }
    if (i + 1 < intentos) await new Promise((ok) => setTimeout(ok, 2000 * (i + 1)));
  }
  throw new RatesError(`${u.hostname} no respondió (${ultimo})`);
}

// Una respuesta con otra forma es error de la fuente (código 5), no un stack trace.
function leer(fuente, parser, ...args) {
  try { return parser(...args); } catch (e) {
    if (e instanceof RatesError) throw e;
    throw new RatesError(`${fuente} respondió en un formato inesperado (${e.name})`);
  }
}

// ── Parsers puros ───────────────────────────────────────────────────────
export function parseFred(t) {
  const filas = csv(t);
  if (!filas.length || filas[0][1] !== 'CPIAUCNS') throw new TypeError('FRED: cabecera inesperada');
  return Object.fromEntries(filas.slice(1).filter((r) => num(r[1])).map((r) => [fecha(r[0]).slice(0, 7), num(r[1])]));
}
export function parseBls(t) {
  const d = JSON.parse(t);
  if (d.status !== 'REQUEST_SUCCEEDED') throw new RatesError(limpio(`BLS: ${d.status} ${(d.message || []).join(' ')}`.trim()));
  // BLS publica "-" en meses sin recolección (p. ej. oct 2025): se saltan.
  return Object.fromEntries(d.Results.series[0].data
    .map((x) => [`${x.year}-${String(x.period).slice(1)}`, x])
    .filter(([mes, x]) => String(x.period).startsWith('M') && x.period !== 'M13' && RE_MES.test(mes) && num(x.value))
    .map(([mes, x]) => [mes, num(x.value)]));
}
export function parseBce(t) {
  const [cab, ...filas] = csv(t); const iT = cab.indexOf('TIME_PERIOD'), iV = cab.indexOf('OBS_VALUE');
  if (iT < 0 || iV < 0) throw new TypeError('BCE: cabecera inesperada');
  return filas.filter((r) => num(r[iV])).map((r) => [fecha(r[iT]), 1 / num(r[iV])]);
}
const MES = { Jan: '01', Feb: '02', Mar: '03', Apr: '04', May: '05', Jun: '06', Jul: '07', Aug: '08', Sep: '09', Oct: '10', Nov: '11', Dec: '12' };
export const parseBoe = (t) => csv(t).slice(1).filter((r) => num(r[1])).map((r) => {
  const [d, m, a] = r[0].trim().split(' '); return [fecha(`${a}-${MES[m]}-${String(d).padStart(2, '0')}`), 1 / num(r[1])];
});
export function parseH10(t, moneda) {
  const filas = csv(t); const i = filas.findIndex((r) => r[0] === 'Time Period');
  if (i < 0) throw new TypeError('H.10: sin cabecera');
  const j = filas[i].findIndex((c) => H10[c]?.[0] === moneda); if (j < 0) return [];
  const inv = H10[filas[i][j]][1];
  return filas.slice(i + 1).filter((r) => num(r[j])).map((r) => [fecha(r[0]), inv ? 1 / num(r[j]) : num(r[j])]);
}
export const parseTrm = (t) => JSON.parse(t).filter((x) => num(x.valor)).map((x) => [fecha(x.vigenciadesde), num(x.valor)]);
export const parseBanxico = (t) => (JSON.parse(t).bmx.series[0].datos || []).filter((d) => num(d.dato))
  .map((d) => [fecha(`${d.fecha.slice(6)}-${d.fecha.slice(3, 5)}-${d.fecha.slice(0, 2)}`), num(d.dato)]);

// ── Validación de lo que dicen las fuentes ──────────────────────────────
export function validarTipoDeCambio(moneda, f, valor, fuente, hoy = hoyLocal()) {
  const [lo, hi] = BANDAS[moneda];
  if (!(valor >= lo && valor <= hi)) throw new RatesError(`${fuente} dio ${valor} ${moneda}/USD, fuera de la banda posible ${lo}–${hi}; no se usa`);
  const dias = Math.round((hoy - new Date(`${f}T00:00:00Z`)) / 864e5);
  if (dias < -1) throw new RatesError(`${fuente} dio un tipo de cambio con fecha futura (${f}); no se usa`);
  if (dias > DIAS_ERROR) throw new RatesError(`el último tipo de cambio de ${fuente} es del ${f} (${dias} días); demasiado viejo`);
  return dias > DIAS_AVISO ? [`el tipo de cambio es del ${f} (${dias} días)`] : [];
}

export function validarCpi(serie, fuente, hoy = hoyLocal()) {
  const base = serie[EPOCA_CPI];
  if (!base) throw new RatesError(`${fuente}: sin CPI de enero 2025`);
  if (Math.abs(base / CPI_BASE - 1) > 1e-4) throw new RatesError(`${fuente} dice que el CPI de enero 2025 es ${base}; el publicado es ${CPI_BASE}. No se usa`);
  const mes = Object.keys(serie).sort().pop(); const ultimo = serie[mes];
  const [y, m] = mes.split('-').map(Number);
  const meses = (hoy.getUTCFullYear() - y) * 12 + (hoy.getUTCMonth() + 1) - m;
  if (meses < 0) throw new RatesError(`${fuente} dio un CPI de un mes futuro (${mes}); no se usa`);
  if (!(ultimo / CPI_BASE >= 0.5 && ultimo / CPI_BASE <= 3)) throw new RatesError(`${fuente} dio un CPI de ${ultimo} para ${mes}; imposible frente a ${CPI_BASE}`);
  if (meses > MESES_ERROR_CPI) throw new RatesError(`el último CPI de ${fuente} es de ${mes}; demasiado viejo`);
  return { mes, ultimo, avisos: meses > MESES_AVISO_CPI ? [`el último CPI publicado es de ${mes}`] : [] };
}

// ── Descargas ───────────────────────────────────────────────────────────
async function h10(m) {
  const fuente = 'Reserva Federal H.10';
  const t = await get('https://www.federalreserve.gov/datadownload/Output.aspx?rel=H10&series=60f32914ab61dfab590e0e470153e3ae&lastobs=15&from=&to=&filetype=csv&label=include&layout=seriescolumn');
  return { obs: leer(fuente, parseH10, t, m), fuente };
}

// Tipo de cambio de una moneda, sin CPI: lo que usa `convertir` y lo que un servicio de tasas consume como
// biblioteca (import { tipoDeCambio } from 'ratesjos'). Mismas fuentes, mismas defensas.
export async function tipoDeCambio(m) {
  const hoy = hoyLocal(), desde = new Date(hoy - 14 * 864e5);
  const avisos = [];
  let obs, fuente;
  const tok = (process.env.BANXICO_TOKEN || '').trim();
  if (m === 'MXN' && tok) {
    try {
      fuente = 'Banxico FIX';
      obs = leer(fuente, parseBanxico, await get(`https://www.banxico.org.mx/SieAPIRest/service/v1/series/SF43718/datos/${iso(desde)}/${iso(hoy)}`,
        { 'Bmx-Token': tok, Accept: 'application/json' }));
      if (!obs.length) throw new RatesError('Banxico no devolvió datos');
    } catch (e) {
      if (!(e instanceof RatesError)) throw e;
      avisos.push(`Banxico falló (${e.message}); se usa el H.10`); // el mensaje nunca incluye el token
      ({ obs, fuente } = await h10(m));
    }
  } else if (m === 'EUR') {
    fuente = 'BCE';
    obs = leer(fuente, parseBce, await get(`https://data-api.ecb.europa.eu/service/data/EXR/D.USD.EUR.SP00.A?startPeriod=${iso(desde)}&format=csvdata&detail=dataonly`));
  } else if (m === 'GBP') {
    const f = (d) => `${String(d.getUTCDate()).padStart(2, '0')}/${Object.keys(MES)[d.getUTCMonth()]}/${d.getUTCFullYear()}`;
    fuente = 'Banco de Inglaterra';
    obs = leer(fuente, parseBoe, await get(`https://www.bankofengland.co.uk/boeapps/database/_iadb-fromshowcolumns.asp?csv.x=yes&Datefrom=${f(desde)}&Dateto=now&SeriesCodes=XUDLUSS&CSVF=TN&UsingCodes=Y&VPD=Y&VFD=N`));
  } else if (m === 'COP') {
    fuente = 'Banco de la República (TRM)';
    obs = leer(fuente, parseTrm, await get('https://www.datos.gov.co/resource/32sa-8pi3.json?$order=vigenciadesde%20DESC&$limit=5'));
  } else {
    ({ obs, fuente } = await h10(m));
  }
  if (!obs.length) throw new RatesError(`${fuente} no devolvió datos de ${m}`);
  const [f, valor] = obs.sort()[obs.length - 1];
  return { fecha: f, por_usd: valor, fuente, avisos: [...avisos, ...validarTipoDeCambio(m, f, valor, fuente)] };
}

// ── Tasa fiscal (MXN) ───────────────────────────────────────────────────
// Banxico: el FIX se determina cada día hábil, se publica en el DOF el día hábil siguiente y «para pagos»
// se usa el publicado en el DOF el día hábil anterior. Con la serie del FIX basta: para pagos del día D es el
// penúltimo FIX con fecha anterior a D (el último se publica en el DOF y rige hasta el día siguiente).
// Comprobado contra la tabla de Banxico del 4 al 10 de diciembre de 2026 (test/ratesjos.test.mjs).
export function paraPagos(obs, dia) {
  const antes = obs.filter(([f]) => f < dia).sort();
  if (antes.length < 2) throw new RatesError(`Banxico no devolvió FIX suficientes antes de ${dia}`);
  const [fechaFix, valor] = antes[antes.length - 2];
  return { para_pagos: dia, fecha_fix: fechaFix, publicado_dof: antes[antes.length - 1][0], por_usd: valor };
}

// La fiscal sólo sale de Banxico: sin token o sin respuesta es código 5, nunca el H.10 ni otra fuente.
export async function tipoDeCambioFiscal(hoy = hoyLocal()) {
  const tok = (process.env.BANXICO_TOKEN || '').trim();
  if (!tok) throw new RatesError('la tasa fiscal sólo sale de Banxico y falta BANXICO_TOKEN');
  const fuente = 'Banxico FIX (DOF, para pagos)';
  const desde = new Date(hoy - 21 * 864e5);
  const obs = leer(fuente, parseBanxico, await get(`https://www.banxico.org.mx/SieAPIRest/service/v1/series/SF43718/datos/${iso(desde)}/${iso(hoy)}`,
    { 'Bmx-Token': tok, Accept: 'application/json' }));
  const r = paraPagos(obs, iso(hoy));
  return { ...r, fuente, avisos: validarTipoDeCambio('MXN', r.fecha_fix, r.por_usd, fuente, hoy) };
}

async function cpi() {
  const intentos = [
    ['FRED CPIAUCNS', async () => leer('FRED', parseFred, await get('https://fred.stlouisfed.org/graph/fredgraph.csv?id=CPIAUCNS&cosd=2025-01-01'))],
    ['BLS CUUR0000SA0', async () => leer('BLS', parseBls, await get(`https://api.bls.gov/publicAPI/v1/timeseries/data/CUUR0000SA0?startyear=2025&endyear=${new Date().getFullYear()}`))],
  ];
  const errores = [];
  for (const [fuente, leerSerie] of intentos) {
    try {
      const s = await leerSerie();
      const { mes, ultimo, avisos } = validarCpi(s, fuente);
      return { base: s[EPOCA_CPI], mes, ultimo, fuente, avisos };
    } catch (e) {
      if (!(e instanceof RatesError)) throw e;
      errores.push(e.message);
    }
  }
  throw new RatesError(`no hay CPI de EE. UU.: ${errores.join(' | ')}`);
}

export async function convertir(monto, moneda) {
  if (typeof monto !== 'number' || !Number.isFinite(monto) || monto < 0 || monto > MAX_MONTO) {
    throw new RatesError(`monto inválido: ${limpio(monto, 40)}`, 64);
  }
  const m = parseMoneda(moneda);
  const c = await cpi();
  let tc = { fecha: iso(hoyLocal()), por_usd: 1, fuente: '—', avisos: [] };
  if (m !== 'USD') tc = await tipoDeCambio(m);
  const { avisos: avTc, ...tipo } = tc;
  const porUnidad = (c.base / c.ultimo) / tipo.por_usd;
  return {
    monto, moneda: m, jcm: monto * porUnidad, jcm_por_unidad: porUnidad, tipo_de_cambio: tipo,
    cpi_us: { base: { mes: EPOCA_CPI, valor: c.base }, usado: { mes: c.mes, valor: c.ultimo }, fuente: c.fuente },
    avisos: [...c.avisos, ...avTc],
    powered_by: POWERED_BY,
  };
}

// ── CLI ─────────────────────────────────────────────────────────────────
const fmt = (v, d = 2) => v.toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d });
const USO = 'uso: ratesjos <monto> <moneda> [--json]   ej. ratesjos 200 MXN\n     ratesjos --monedas | --version\n' +
  'códigos: 0 listo · 4 moneda no soportada · 5 fuente no disponible o dato inválido · 64 uso';
const BANDERAS = new Set(['--json', '--monedas', '--version', '--help', '-h']);

export async function main(argv) {
  const banderas = argv.filter((a) => a.startsWith('-') && !/^-?\d/.test(a.slice(1)));
  const args = argv.filter((a) => !banderas.includes(a));
  const desconocida = banderas.find((b) => !BANDERAS.has(b));
  if (desconocida) { console.error(`ratesjos: opción desconocida ${limpio(desconocida, 30)}\n${USO}`); return 64; }
  if (banderas.includes('--help') || banderas.includes('-h')) { console.log(USO); return 0; }
  if (banderas.includes('--version')) { console.log(`${NOMBRE} ${VERSION}`); return 0; }
  if (banderas.includes('--monedas')) { console.log(MONEDAS.join(' ')); return 0; }
  if (args.length !== 2) { console.error(USO); return 64; }
  let r;
  try { r = await convertir(parseMonto(args[0]), args[1]); } catch (e) {
    if (e instanceof RatesError) { console.error(`ratesjos: ${e.message}`); return e.codigo; }
    console.error(`ratesjos: error interno (${e?.name}); repórtalo en github.com/josfox-jos/rates.jos`); // nunca un stack trace
    return 5;
  }
  for (const a of r.avisos) console.error(`ratesjos: aviso: ${a}`);
  if (banderas.includes('--json')) { console.log(JSON.stringify(r)); return 0; }
  const t = r.tipo_de_cambio, c = r.cpi_us;
  console.log(`${fmt(r.monto)} ${r.moneda} = ${fmt(r.jcm)} JCM`);
  if (r.moneda !== 'USD') console.log(`  tipo de cambio ${fmt(t.por_usd, 4)} ${r.moneda}/USD · ${t.fuente} · ${t.fecha}`);
  console.log(`  CPI-US ${c.usado.mes} ${c.usado.valor} vs ${c.base.mes} ${c.base.valor} · ${c.fuente}`);
  console.log(`  ${NOMBRE} · ${r.powered_by}`);
  return 0;
}

// Corre como comando (npx, bin de npm, node bin/ratesjos.mjs); no corre al importarlo desde las pruebas.
const entrada = (() => { try { return pathToFileURL(realpathSync(process.argv[1])).href; } catch { return ''; } })();
if (import.meta.url === entrada) {
  main(process.argv.slice(2)).then((code) => { process.exitCode = code; });
}
