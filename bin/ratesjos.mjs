#!/usr/bin/env node
// JFX rates.jos — montos en JCM. Mismas fuentes y misma fórmula que el cliente Python (src/ratesjos).
//   jcm = monto / (moneda por USD) × CPI(ene 2025) / CPI(último mes publicado)
// Sin dependencias: Node 18+ (fetch nativo).
import { realpathSync } from 'node:fs';
import { pathToFileURL } from 'node:url';

export const VERSION = '0.1.1';
export const NOMBRE = 'JFX rates.jos';
export const POWERED_BY = 'Powered by .jos — #JOSFOX.AI';
const EPOCA_CPI = '2025-01';
const UA = `ratesjos/${VERSION} (+https://github.com/josfox-jos/rates.jos)`;

// Columna del H.10 → [moneda, true si la columna es USD por unidad y hay que invertir]
const H10 = {
  'RXI_N.B.MX': ['MXN', false], 'RXI$US_N.B.EU': ['EUR', true], 'RXI$US_N.B.UK': ['GBP', true],
  'RXI_N.B.CH': ['CNY', false], 'RXI_N.B.CA': ['CAD', false], 'RXI_N.B.JA': ['JPY', false],
  'RXI_N.B.BZ': ['BRL', false], 'RXI_N.B.IN': ['INR', false], 'RXI_N.B.KO': ['KRW', false],
  'RXI_N.B.SZ': ['CHF', false], 'RXI$US_N.B.AL': ['AUD', true],
};
export const MONEDAS = [...new Set(['USD', 'EUR', 'GBP', 'COP', ...Object.values(H10).map(([m]) => m)])].sort();

export class RatesError extends Error {
  constructor(msg, codigo = 5) { super(msg); this.codigo = codigo; }
}

const num = (s) => { const v = Number(String(s ?? '').replace(/,/g, '').trim()); return Number.isFinite(v) && v > 0 ? v : null; };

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

async function get(url, headers = {}, intentos = 3) {
  let ultimo;
  for (let i = 0; i < intentos; i++) {
    try {
      const r = await fetch(url, { headers: { 'User-Agent': UA, ...headers }, signal: AbortSignal.timeout(30000) });
      if (r.ok) return await r.text();
      ultimo = `HTTP ${r.status}`;
      if ([400, 401, 403, 404].includes(r.status)) break;
    } catch (e) { ultimo = e.message; }
    await new Promise((ok) => setTimeout(ok, 2000 * (i + 1)));
  }
  throw new RatesError(`${new URL(url).host} no respondió (${ultimo})`);
}

// ── Parsers puros ───────────────────────────────────────────────────────
export const parseFred = (t) => Object.fromEntries(csv(t).slice(1).filter((r) => num(r[1])).map((r) => [r[0].slice(0, 7), num(r[1])]));
export function parseBls(t) {
  const d = JSON.parse(t);
  if (d.status !== 'REQUEST_SUCCEEDED') throw new RatesError(`BLS: ${d.status} ${(d.message || []).join(' ')}`);
  return Object.fromEntries(d.Results.series[0].data
    .filter((x) => x.period.startsWith('M') && x.period !== 'M13' && num(x.value))
    .map((x) => [`${x.year}-${x.period.slice(1)}`, num(x.value)]));
}
export function parseBce(t) {
  const [cab, ...filas] = csv(t); const iT = cab.indexOf('TIME_PERIOD'), iV = cab.indexOf('OBS_VALUE');
  return filas.filter((r) => num(r[iV])).map((r) => [r[iT], 1 / num(r[iV])]);
}
const MES = { Jan: '01', Feb: '02', Mar: '03', Apr: '04', May: '05', Jun: '06', Jul: '07', Aug: '08', Sep: '09', Oct: '10', Nov: '11', Dec: '12' };
export const parseBoe = (t) => csv(t).slice(1).filter((r) => num(r[1])).map((r) => {
  const [d, m, a] = r[0].trim().split(' '); return [`${a}-${MES[m]}-${d.padStart(2, '0')}`, 1 / num(r[1])];
});
export function parseH10(t, moneda) {
  const filas = csv(t); const i = filas.findIndex((r) => r[0] === 'Time Period');
  const j = filas[i].findIndex((c) => H10[c]?.[0] === moneda); if (j < 0) return [];
  const inv = H10[filas[i][j]][1];
  return filas.slice(i + 1).filter((r) => num(r[j])).map((r) => [r[0], inv ? 1 / num(r[j]) : num(r[j])]);
}
export const parseTrm = (t) => JSON.parse(t).filter((x) => num(x.valor)).map((x) => [x.vigenciadesde.slice(0, 10), num(x.valor)]);
export const parseBanxico = (t) => (JSON.parse(t).bmx.series[0].datos || []).filter((d) => num(d.dato))
  .map((d) => [`${d.fecha.slice(6)}-${d.fecha.slice(3, 5)}-${d.fecha.slice(0, 2)}`, num(d.dato)]);

// ── Descargas ───────────────────────────────────────────────────────────
const iso = (d) => d.toISOString().slice(0, 10);
async function tipoDeCambio(m) {
  const hoy = new Date(), desde = new Date(Date.now() - 14 * 864e5);
  let obs, fuente;
  if (m === 'MXN' && process.env.BANXICO_TOKEN) {
    obs = parseBanxico(await get(`https://www.banxico.org.mx/SieAPIRest/service/v1/series/SF43718/datos/${iso(desde)}/${iso(hoy)}`,
      { 'Bmx-Token': process.env.BANXICO_TOKEN, Accept: 'application/json' })); fuente = 'Banxico FIX';
  } else if (m === 'EUR') {
    obs = parseBce(await get(`https://data-api.ecb.europa.eu/service/data/EXR/D.USD.EUR.SP00.A?startPeriod=${iso(desde)}&format=csvdata&detail=dataonly`)); fuente = 'BCE';
  } else if (m === 'GBP') {
    const f = (d) => `${String(d.getUTCDate()).padStart(2, '0')}/${Object.keys(MES)[d.getUTCMonth()]}/${d.getUTCFullYear()}`;
    obs = parseBoe(await get(`https://www.bankofengland.co.uk/boeapps/database/_iadb-fromshowcolumns.asp?csv.x=yes&Datefrom=${f(desde)}&Dateto=now&SeriesCodes=XUDLUSS&CSVF=TN&UsingCodes=Y&VPD=Y&VFD=N`)); fuente = 'Banco de Inglaterra';
  } else if (m === 'COP') {
    obs = parseTrm(await get('https://www.datos.gov.co/resource/32sa-8pi3.json?$order=vigenciadesde%20DESC&$limit=5')); fuente = 'Banco de la República (TRM)';
  } else {
    obs = parseH10(await get('https://www.federalreserve.gov/datadownload/Output.aspx?rel=H10&series=60f32914ab61dfab590e0e470153e3ae&lastobs=15&from=&to=&filetype=csv&label=include&layout=seriescolumn'), m); fuente = 'Reserva Federal H.10';
  }
  if (!obs.length) throw new RatesError(`${fuente} no devolvió datos de ${m}`);
  const [fecha, valor] = obs.sort()[obs.length - 1];
  return { fecha, por_usd: valor, fuente };
}

async function cpi() {
  const intentos = [
    ['FRED CPIAUCNS', async () => parseFred(await get('https://fred.stlouisfed.org/graph/fredgraph.csv?id=CPIAUCNS&cosd=2025-01-01'))],
    ['BLS CUUR0000SA0', async () => parseBls(await get(`https://api.bls.gov/publicAPI/v1/timeseries/data/CUUR0000SA0?startyear=2025&endyear=${new Date().getFullYear()}`))],
  ];
  const errores = [];
  for (const [fuente, leer] of intentos) {
    try {
      const s = await leer();
      if (s[EPOCA_CPI]) { const mes = Object.keys(s).sort().pop(); return { base: s[EPOCA_CPI], mes, ultimo: s[mes], fuente }; }
      errores.push(`${fuente}: sin enero 2025`);
    } catch (e) { errores.push(e.message); }
  }
  throw new RatesError(`no hay CPI de EE. UU.: ${errores.join(' | ')}`);
}

export async function convertir(monto, moneda) {
  const m = moneda.toUpperCase();
  if (!MONEDAS.includes(m)) throw new RatesError(`moneda ${m} no soportada; hay: ${MONEDAS.join(' ')}`, 4);
  const c = await cpi();
  const tc = m === 'USD' ? { fecha: iso(new Date()), por_usd: 1, fuente: '—' } : await tipoDeCambio(m);
  const porUnidad = (c.base / c.ultimo) / tc.por_usd;
  return {
    monto, moneda: m, jcm: monto * porUnidad, jcm_por_unidad: porUnidad, tipo_de_cambio: tc,
    cpi_us: { base: { mes: EPOCA_CPI, valor: c.base }, usado: { mes: c.mes, valor: c.ultimo }, fuente: c.fuente },
    powered_by: POWERED_BY,
  };
}

// ── CLI ─────────────────────────────────────────────────────────────────
const fmt = (v, d = 2) => v.toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d });

export async function main(argv) {
  const json = argv.includes('--json');
  const args = argv.filter((a) => !a.startsWith('--'));
  if (argv.includes('--version')) { console.log(`${NOMBRE} ${VERSION}`); return 0; }
  if (argv.includes('--monedas')) { console.log(MONEDAS.join(' ')); return 0; }
  if (args.length !== 2) { console.error('uso: ratesjos <monto> <moneda> [--json]   ej. ratesjos 200 MXN'); return 64; }
  const monto = num(args[0].replace(/,/g, '')) ?? (Number(args[0]) === 0 ? 0 : null);
  if (monto === null) { console.error('ratesjos: el monto debe ser un número'); return 64; }
  let r;
  try { r = await convertir(monto, args[1]); } catch (e) {
    if (e instanceof RatesError) { console.error(`ratesjos: ${e.message}`); return e.codigo; }
    throw e;
  }
  if (json) { console.log(JSON.stringify(r)); return 0; }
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
