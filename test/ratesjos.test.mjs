// Pruebas sin red:  npm test
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  parseFred, parseBls, parseH10, parseBce, parseBoe, parseTrm, parseBanxico, parseMonto, parseMoneda,
  validarTipoDeCambio, validarCpi, convertir, main, RatesError,
} from '../bin/ratesjos.mjs';

const CASOS = JSON.parse(readFileSync(new URL('../tests/casos_monto.json', import.meta.url), 'utf8'));
const HOY = new Date(Date.UTC(2026, 11, 9));
const codigo = (f) => { try { f(); return 0; } catch (e) { assert.ok(e instanceof RatesError, e.stack); return e.codigo; } };

test('FRED salta meses sin dato', () => {
  assert.deepEqual(parseFred('observation_date,CPIAUCNS\n2025-01-01,317.671\n2025-10-01,.\n2026-10-01,337.511\n'),
    { '2025-01': 317.671, '2026-10': 337.511 });
});

test('BLS salta «-» y el promedio anual', () => {
  const t = JSON.stringify({ status: 'REQUEST_SUCCEEDED', Results: { series: [{ data: [
    { year: '2026', period: 'M10', value: '337.511' }, { year: '2025', period: 'M01', value: '317.671' },
    { year: '2025', period: 'M13', value: '320' }, { year: '2025', period: 'M10', value: '-' }] }] } });
  assert.deepEqual(parseBls(t), { '2026-10': 337.511, '2025-01': 317.671 });
});

test('H.10 respeta el sentido de cada columna y salta ND', () => {
  const t = '"Series Description","Euro","Mexican Peso"\n"Time Period","RXI$US_N.B.EU","RXI_N.B.MX"\n2026-12-04,1.0841,19.7440\n2026-12-05,ND,ND\n';
  assert.deepEqual(parseH10(t, 'MXN'), [['2026-12-04', 19.744]]);
  assert.equal(parseH10(t, 'EUR')[0][1], 1 / 1.0841);
});

test('BCE, BoE, TRM y Banxico', () => {
  assert.equal(parseBce('TIME_PERIOD,OBS_VALUE\n2026-12-09,1.088\n')[0][1], 1 / 1.088);
  assert.equal(parseBoe('DATE,XUDLUSS\n08 Dec 2026,1.3012\n')[0][0], '2026-12-08');
  assert.deepEqual(parseTrm('[{"valor":"3486.37","vigenciadesde":"2026-12-10T00:00:00.000"}]'), [['2026-12-10', 3486.37]]);
  assert.deepEqual(parseBanxico('{"bmx":{"series":[{"datos":[{"fecha":"09/12/2026","dato":"19.7590"},{"fecha":"10/12/2026","dato":"N/E"}]}]}}'),
    [['2026-12-09', 19.759]]);
});

test('datos hostiles: Infinity, hex, fechas imposibles, cabeceras ajenas', () => {
  assert.deepEqual(parseTrm('[{"valor":"Infinity","vigenciadesde":"2026-12-10"},{"valor":"0x10","vigenciadesde":"2026-12-10"}]'), []);
  assert.throws(() => parseTrm('[{"valor":"3486.37","vigenciadesde":"2026-02-30T00:00:00"}]'));
  assert.throws(() => parseH10('"Time Period","RXI_N.B.MX"\n\x1b[31m,19.7\n', 'MXN'));
  assert.throws(() => parseFred('otra,cosa\n1,2\n'));
  assert.throws(() => parseBce('A,B\n1,2\n'));
});

test('el mensaje de una fuente llega sin escapes de terminal', () => {
  assert.throws(() => parseBls(JSON.stringify({ status: 'X', message: ['\x1b]0;hack\x07 límite'] })),
    (e) => e instanceof RatesError && !e.message.includes('\x1b'));
});

test('tipo de cambio: banda y antigüedad', () => {
  assert.equal(codigo(() => validarTipoDeCambio('MXN', '2026-12-04', 1 / 19.744, 'H.10', HOY)), 5);
  assert.equal(codigo(() => validarTipoDeCambio('COP', '2026-12-04', 3.48637, 'TRM', HOY)), 5);
  assert.deepEqual(validarTipoDeCambio('MXN', '2026-12-04', 19.744, 'H.10', HOY), []);
  assert.equal(validarTipoDeCambio('MXN', '2026-11-20', 19.744, 'H.10', HOY).length, 1);
  assert.equal(codigo(() => validarTipoDeCambio('MXN', '2026-09-01', 19.744, 'H.10', HOY)), 5);
  assert.equal(codigo(() => validarTipoDeCambio('MXN', '2027-01-01', 19.744, 'H.10', HOY)), 5);
});

test('CPI: base fija, sin meses futuros ni escalas rotas', () => {
  assert.deepEqual(validarCpi({ '2025-01': 317.671, '2026-10': 337.511 }, 'FRED', HOY), { mes: '2026-10', ultimo: 337.511, avisos: [] });
  for (const malo of [{ '2025-01': 300, '2026-10': 337.511 }, { '2026-10': 337.511 }, { '2025-01': 317.671, '2027-03': 340 },
    { '2025-01': 317.671, '2026-10': 3375.11 }, { '2025-01': 317.671, '2026-01': 330 }]) {
    assert.equal(codigo(() => validarCpi(malo, 'FRED', HOY)), 5, JSON.stringify(malo));
  }
  assert.equal(validarCpi({ '2025-01': 317.671, '2026-07': 335 }, 'FRED', HOY).avisos.length, 1);
});

test('montos: los mismos casos que Python', () => {
  for (const [texto, esperado] of Object.entries(CASOS.validos)) assert.equal(parseMonto(texto), esperado, texto);
  for (const texto of CASOS.invalidos) assert.equal(codigo(() => parseMonto(texto)), 64, JSON.stringify(texto));
});

test('moneda', () => {
  assert.equal(parseMoneda(' mxn '), 'MXN');
  assert.equal(codigo(() => parseMoneda('XYZ')), 4);
  for (const m of ['MX', 'MXNN', 'M1N', '', '\x1b[0m']) assert.equal(codigo(() => parseMoneda(m)), 64, JSON.stringify(m));
});

test('convertir rechaza montos raros sin tocar la red', async () => {
  for (const m of [NaN, Infinity, -1, true, '200', 1e16]) {
    await assert.rejects(convertir(m, 'USD'), (e) => e instanceof RatesError && e.codigo === 64, String(m));
  }
  await assert.rejects(convertir(1, 'XYZ'), (e) => e instanceof RatesError && e.codigo === 4);
});

test('CLI: códigos de uso', async (t) => {
  t.mock.method(console, 'error', () => {});
  t.mock.method(console, 'log', () => {});
  assert.equal(await main(['nan', 'MXN']), 64);
  assert.equal(await main(['-5', 'MXN']), 64);
  assert.equal(await main(['200']), 64);
  assert.equal(await main(['200', 'MXN', '--jsno']), 64);
  assert.equal(await main(['1', 'XYZ']), 4);
  assert.equal(await main(['--version']), 0);
});
