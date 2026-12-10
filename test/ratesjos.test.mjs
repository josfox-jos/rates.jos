// Pruebas sin red:  npm test
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { parseFred, parseBls, parseH10, parseBce, parseBoe, parseTrm, parseBanxico, convertir, RatesError } from '../bin/ratesjos.mjs';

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

test('moneda no soportada → código 4 sin tocar la red', async () => {
  await assert.rejects(convertir(1, 'XYZ'), (e) => e instanceof RatesError && e.codigo === 4);
});
