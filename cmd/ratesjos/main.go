// Command ratesjos — JFX rates.jos: montos en JCM (JOSFOX Constant Money).
//
//	1 JCM = el poder de compra de 1.00 USD el 1 de enero de 2025.
//	jcm = monto / (moneda por USD) × CPI(ene 2025) / CPI(último mes publicado)
//
// Mismas fuentes, misma fórmula y mismas defensas que los clientes Python
// (src/ratesjos/__init__.py, donde está explicada cada una) y Node (bin/ratesjos.mjs).
// Sólo biblioteca estándar.
//
//	go run github.com/josfox-jos/rates.jos/cmd/ratesjos@latest 200 MXN
package main

import (
	"encoding/csv"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"net/http"
	"net/url"
	"os"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"
)

const (
	Version   = "0.2.0"
	Nombre    = "JFX rates.jos"
	PoweredBy = "Powered by .jos — #JOSFOX.AI"
	EpocaCPI  = "2025-01"
	// CPI-U sin ajuste estacional de enero 2025; el BLS no revisa la serie sin ajustar.
	CPIBase  = 317.671
	MaxBytes = 2_000_000
	MaxMonto = 1e15

	diasAviso, diasError         = 10, 45
	mesesAvisoCPI, mesesErrorCPI = 3, 9
)

var ua = "ratesjos/" + Version + " (+https://github.com/josfox-jos/rates.jos)"

// Hosts son las únicas fuentes a las que se conecta (misma lista que HOSTS en Python).
var Hosts = map[string]bool{
	"fred.stlouisfed.org": true, "api.bls.gov": true, "data-api.ecb.europa.eu": true, "www.bankofengland.co.uk": true,
	"www.datos.gov.co": true, "www.federalreserve.gov": true, "www.banxico.org.mx": true,
}

type columnaH10 struct {
	moneda   string
	invertir bool // la columna es USD por unidad
}

var h10 = map[string]columnaH10{
	"RXI_N.B.MX": {"MXN", false}, "RXI$US_N.B.EU": {"EUR", true}, "RXI$US_N.B.UK": {"GBP", true},
	"RXI_N.B.CH": {"CNY", false}, "RXI_N.B.CA": {"CAD", false}, "RXI_N.B.JA": {"JPY", false},
	"RXI_N.B.BZ": {"BRL", false}, "RXI_N.B.IN": {"INR", false}, "RXI_N.B.KO": {"KRW", false},
	"RXI_N.B.SZ": {"CHF", false}, "RXI$US_N.B.AL": {"AUD", true},
}

// Bandas: unidades por USD fuera de aquí = dato invertido, en otra escala o roto.
// Misma tabla que BANDAS en Python; main_test.go falla si difieren.
var Bandas = map[string][2]float64{
	"AUD": {0.8, 3}, "BRL": {1.5, 20}, "CAD": {0.8, 3}, "CHF": {0.4, 2.5}, "CNY": {3, 15}, "COP": {1000, 12000},
	"EUR": {0.4, 2}, "GBP": {0.3, 1.5}, "INR": {30, 250}, "JPY": {50, 500}, "KRW": {500, 3500}, "MXN": {5, 60},
}

var Monedas = func() []string {
	set := map[string]bool{"USD": true, "EUR": true, "GBP": true, "COP": true}
	for _, c := range h10 {
		set[c.moneda] = true
	}
	out := make([]string, 0, len(set))
	for m := range set {
		out = append(out, m)
	}
	sort.Strings(out)
	return out
}()

var (
	reMonto = regexp.MustCompile(`^(\d{1,3}(,\d{3})+|\d+)(\.\d+)?$`)
	reFecha = regexp.MustCompile(`^\d{4}-\d{2}-\d{2}$`)
	reMes   = regexp.MustCompile(`^\d{4}-\d{2}$`)
	reNum   = regexp.MustCompile(`^[+]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$`)
	reCtl   = regexp.MustCompile(`[\x00-\x1f\x7f-\x{9f}]`)
	reISO   = regexp.MustCompile(`^[A-Z]{3}$`)
)

// RatesError lleva el código de salida: 4 moneda no soportada, 5 fuente o dato inválido, 64 uso.
type RatesError struct {
	Msg    string
	Codigo int
}

func (e *RatesError) Error() string { return e.Msg }

func fallo(codigo int, formato string, a ...any) *RatesError {
	return &RatesError{Msg: fmt.Sprintf(formato, a...), Codigo: codigo}
}

// limpio deja un texto de una fuente o del usuario apto para la terminal: sin controles ni escapes ANSI.
func limpio(s string, n int) string {
	r := []rune(reCtl.ReplaceAllString(s, " "))
	if len(r) > n {
		r = r[:n]
	}
	return string(r)
}

// ParseMonto acepta «200», «1,000.50», «0.5». Nada de nan, inf, negativos, exponentes ni hex.
func ParseMonto(texto string) (float64, error) {
	t := strings.TrimSpace(texto)
	if len(t) > 40 || !reMonto.MatchString(t) {
		return 0, fallo(64, "el monto debe ser un número positivo como 200 o 1,000.50 (recibí «%s»)", limpio(t, 40))
	}
	v, err := strconv.ParseFloat(strings.ReplaceAll(t, ",", ""), 64)
	if err != nil || v > MaxMonto {
		return 0, fallo(64, "el monto máximo es 1,000,000,000,000,000")
	}
	return v, nil
}

func ParseMoneda(texto string) (string, error) {
	m := strings.ToUpper(strings.TrimSpace(texto))
	if !reISO.MatchString(m) {
		return "", fallo(64, "la moneda es un código de 3 letras como MXN (recibí «%s»)", limpio(texto, 20))
	}
	for _, x := range Monedas {
		if x == m {
			return m, nil
		}
	}
	return "", fallo(4, "moneda %s no soportada; hay: %s", m, strings.Join(Monedas, " "))
}

// num: número finito y positivo, u ok=false («-», «ND», «.», «N/E», vacío, NaN, Infinity…).
func num(s string) (float64, bool) {
	t := strings.TrimSpace(strings.ReplaceAll(s, ",", ""))
	if !reNum.MatchString(t) {
		return 0, false
	}
	v, err := strconv.ParseFloat(t, 64)
	if err != nil || math.IsInf(v, 0) || math.IsNaN(v) || v <= 0 {
		return 0, false
	}
	return v, true
}

func fecha(s string) (string, error) {
	if len(s) > 10 {
		s = s[:10]
	}
	if !reFecha.MatchString(s) {
		return "", fmt.Errorf("fecha inválida %q", s)
	}
	if _, err := time.Parse("2006-01-02", s); err != nil { // 2026-02-30 → error
		return "", fmt.Errorf("fecha inválida %q", s)
	}
	return s, nil
}

// ── Red ─────────────────────────────────────────────────────────────────

// cliente no sigue redirecciones: el token de Banxico nunca viaja a otro host.
var cliente = &http.Client{
	Timeout:       30 * time.Second,
	CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
}

var pausa = func(i int) { time.Sleep(time.Duration(2*(i+1)) * time.Second) }

func get(raw string, headers map[string]string) (string, error) {
	u, err := url.Parse(raw)
	if err != nil || u.Scheme != "https" || !Hosts[u.Hostname()] {
		host := ""
		if u != nil {
			host = u.Scheme + "://" + u.Hostname()
		}
		return "", fallo(5, "URL fuera de las fuentes permitidas: %s", limpio(host, 80))
	}
	ultimo := ""
	for i := 0; i < 3; i++ {
		cuerpo, status, err := intento(raw, headers)
		var re *RatesError
		switch {
		case errors.As(err, &re):
			return "", re
		case err != nil:
			ultimo = limpio(err.Error(), 120)
		case status >= 200 && status < 300:
			return cuerpo, nil
		default:
			ultimo = fmt.Sprintf("HTTP %d", status)
			if status == 400 || status == 401 || status == 403 || status == 404 {
				i = 3
				continue
			}
		}
		if i < 2 {
			pausa(i)
		}
	}
	return "", fallo(5, "%s no respondió (%s)", u.Hostname(), ultimo)
}

func intento(raw string, headers map[string]string) (string, int, error) {
	req, err := http.NewRequest(http.MethodGet, raw, nil)
	if err != nil {
		return "", 0, err
	}
	req.Header.Set("User-Agent", ua)
	for k, v := range headers {
		req.Header.Set(k, v)
	}
	resp, err := cliente.Do(req)
	if err != nil {
		return "", 0, err
	}
	defer resp.Body.Close()
	host := req.URL.Hostname()
	if resp.StatusCode >= 300 && resp.StatusCode < 400 {
		return "", 0, fallo(5, "%s redirigió a otro lado; no se sigue", host)
	}
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		return "", resp.StatusCode, nil
	}
	b, err := io.ReadAll(io.LimitReader(resp.Body, MaxBytes+1))
	if err != nil {
		return "", 0, err
	}
	if len(b) > MaxBytes {
		return "", 0, fallo(5, "%s respondió más de 2 MB", host)
	}
	if !utf8.Valid(b) {
		return "", 0, fallo(5, "%s no respondió en UTF-8", host)
	}
	return strings.TrimPrefix(string(b), "FEFF"), resp.StatusCode, nil
}

// leer: una respuesta con otra forma es error de la fuente (código 5), nunca un pánico.
func leer[T any](fuente string, parser func() (T, error)) (res T, err error) {
	defer func() {
		if r := recover(); r != nil {
			err = fallo(5, "%s respondió en un formato inesperado", fuente)
		}
	}()
	res, err = parser()
	var re *RatesError
	if err != nil && !errors.As(err, &re) {
		err = fallo(5, "%s respondió en un formato inesperado (%s)", fuente, limpio(err.Error(), 80))
	}
	return res, err
}

// ── Parsers puros ───────────────────────────────────────────────────────

type Obs struct {
	Fecha string
	Valor float64
}

func leerCSV(t string) ([][]string, error) {
	r := csv.NewReader(strings.NewReader(strings.TrimPrefix(t, "FEFF")))
	r.FieldsPerRecord = -1
	r.LazyQuotes = true
	return r.ReadAll()
}

func ParseFred(t string) (map[string]float64, error) {
	filas, err := leerCSV(t)
	if err != nil {
		return nil, err
	}
	if len(filas) == 0 || len(filas[0]) < 2 || filas[0][1] != "CPIAUCNS" {
		return nil, errors.New("FRED: cabecera inesperada")
	}
	out := map[string]float64{}
	for _, r := range filas[1:] {
		if len(r) < 2 {
			continue
		}
		if v, ok := num(r[1]); ok {
			f, err := fecha(r[0])
			if err != nil {
				return nil, err
			}
			out[f[:7]] = v
		}
	}
	return out, nil
}

func ParseBls(t string) (map[string]float64, error) {
	var d struct {
		Status  string   `json:"status"`
		Message []string `json:"message"`
		Results struct {
			Series []struct {
				Data []struct{ Year, Period, Value string } `json:"data"`
			} `json:"series"`
		} `json:"Results"`
	}
	if err := json.Unmarshal([]byte(t), &d); err != nil {
		return nil, err
	}
	if d.Status != "REQUEST_SUCCEEDED" {
		return nil, fallo(5, "%s", limpio(strings.TrimSpace("BLS: "+d.Status+" "+strings.Join(d.Message, " ")), 200))
	}
	if len(d.Results.Series) == 0 {
		return nil, errors.New("BLS: sin series")
	}
	out := map[string]float64{}
	// BLS publica "-" en meses sin recolección (p. ej. oct 2025): se saltan.
	for _, x := range d.Results.Series[0].Data {
		if !strings.HasPrefix(x.Period, "M") || x.Period == "M13" {
			continue
		}
		mes := x.Year + "-" + x.Period[1:]
		if v, ok := num(x.Value); ok && reMes.MatchString(mes) {
			out[mes] = v
		}
	}
	return out, nil
}

func ParseBce(t string) ([]Obs, error) {
	filas, err := leerCSV(t)
	if err != nil || len(filas) == 0 {
		return nil, errors.New("BCE: sin cabecera")
	}
	iT, iV := -1, -1
	for i, c := range filas[0] {
		switch c {
		case "TIME_PERIOD":
			iT = i
		case "OBS_VALUE":
			iV = i
		}
	}
	if iT < 0 || iV < 0 {
		return nil, errors.New("BCE: cabecera inesperada")
	}
	var out []Obs
	for _, r := range filas[1:] {
		if iV < len(r) && iT < len(r) {
			if v, ok := num(r[iV]); ok {
				f, err := fecha(r[iT])
				if err != nil {
					return nil, err
				}
				out = append(out, Obs{f, 1 / v})
			}
		}
	}
	return out, nil
}

func ParseBoe(t string) ([]Obs, error) {
	filas, err := leerCSV(t)
	if err != nil {
		return nil, err
	}
	var out []Obs
	for i, r := range filas {
		if i == 0 || len(r) < 2 {
			continue
		}
		if v, ok := num(r[1]); ok {
			d, err := time.Parse("2 Jan 2006", strings.TrimSpace(r[0]))
			if err != nil {
				return nil, err
			}
			out = append(out, Obs{d.Format("2006-01-02"), 1 / v})
		}
	}
	return out, nil
}

func ParseH10(t, moneda string) ([]Obs, error) {
	filas, err := leerCSV(t)
	if err != nil {
		return nil, err
	}
	cab := -1
	for i, r := range filas {
		if len(r) > 0 && r[0] == "Time Period" {
			cab = i
			break
		}
	}
	if cab < 0 {
		return nil, errors.New("H.10: sin cabecera")
	}
	var out []Obs
	for j, code := range filas[cab] {
		c, ok := h10[code]
		if !ok || c.moneda != moneda {
			continue
		}
		out = nil
		for _, r := range filas[cab+1:] {
			if j < len(r) {
				if v, ok := num(r[j]); ok {
					f, err := fecha(r[0])
					if err != nil {
						return nil, err
					}
					if c.invertir {
						v = 1 / v
					}
					out = append(out, Obs{f, v})
				}
			}
		}
	}
	return out, nil
}

func ParseTrm(t string) ([]Obs, error) {
	var d []struct {
		Valor         string `json:"valor"`
		Vigenciadesde string `json:"vigenciadesde"`
	}
	if err := json.Unmarshal([]byte(t), &d); err != nil {
		return nil, err
	}
	var out []Obs
	for _, x := range d {
		if v, ok := num(x.Valor); ok {
			f, err := fecha(x.Vigenciadesde)
			if err != nil {
				return nil, err
			}
			out = append(out, Obs{f, v})
		}
	}
	return out, nil
}

func ParseBanxico(t string) ([]Obs, error) {
	var d struct {
		Bmx struct {
			Series []struct {
				Datos []struct{ Fecha, Dato string } `json:"datos"`
			} `json:"series"`
		} `json:"bmx"`
	}
	if err := json.Unmarshal([]byte(t), &d); err != nil {
		return nil, err
	}
	if len(d.Bmx.Series) == 0 {
		return nil, errors.New("Banxico: sin series")
	}
	var out []Obs
	for _, x := range d.Bmx.Series[0].Datos {
		if v, ok := num(x.Dato); ok {
			if len(x.Fecha) != 10 {
				return nil, fmt.Errorf("fecha inválida %q", x.Fecha)
			}
			f, err := fecha(x.Fecha[6:] + "-" + x.Fecha[3:5] + "-" + x.Fecha[:2])
			if err != nil {
				return nil, err
			}
			out = append(out, Obs{f, v})
		}
	}
	return out, nil
}

// ── Validación de lo que dicen las fuentes ──────────────────────────────

func hoyLocal() time.Time {
	n := time.Now()
	return time.Date(n.Year(), n.Month(), n.Day(), 0, 0, 0, 0, time.UTC)
}

func ValidarTipoDeCambio(moneda, f string, valor float64, fuente string, hoy time.Time) ([]string, error) {
	b := Bandas[moneda]
	if !(valor >= b[0] && valor <= b[1]) {
		return nil, fallo(5, "%s dio %g %s/USD, fuera de la banda posible %g–%g; no se usa", fuente, valor, moneda, b[0], b[1])
	}
	fd, err := time.Parse("2006-01-02", f)
	if err != nil {
		return nil, fallo(5, "%s dio una fecha inválida", fuente)
	}
	dias := int(math.Round(hoy.Sub(fd).Hours() / 24))
	switch {
	case dias < -1:
		return nil, fallo(5, "%s dio un tipo de cambio con fecha futura (%s); no se usa", fuente, f)
	case dias > diasError:
		return nil, fallo(5, "el último tipo de cambio de %s es del %s (%d días); demasiado viejo", fuente, f, dias)
	case dias > diasAviso:
		return []string{fmt.Sprintf("el tipo de cambio es del %s (%d días)", f, dias)}, nil
	}
	return []string{}, nil
}

func ValidarCpi(serie map[string]float64, fuente string, hoy time.Time) (string, float64, []string, error) {
	base, ok := serie[EpocaCPI]
	if !ok {
		return "", 0, nil, fallo(5, "%s: sin CPI de enero 2025", fuente)
	}
	if math.Abs(base/CPIBase-1) > 1e-4 {
		return "", 0, nil, fallo(5, "%s dice que el CPI de enero 2025 es %g; el publicado es %g. No se usa", fuente, base, CPIBase)
	}
	mes := ""
	for m := range serie {
		if m > mes {
			mes = m
		}
	}
	ultimo := serie[mes]
	y, _ := strconv.Atoi(mes[:4])
	m, _ := strconv.Atoi(mes[5:])
	meses := (hoy.Year()-y)*12 + int(hoy.Month()) - m
	switch {
	case meses < 0:
		return "", 0, nil, fallo(5, "%s dio un CPI de un mes futuro (%s); no se usa", fuente, mes)
	case !(ultimo/CPIBase >= 0.5 && ultimo/CPIBase <= 3):
		return "", 0, nil, fallo(5, "%s dio un CPI de %g para %s; imposible frente a %g", fuente, ultimo, mes, CPIBase)
	case meses > mesesErrorCPI:
		return "", 0, nil, fallo(5, "el último CPI de %s es de %s; demasiado viejo", fuente, mes)
	case meses > mesesAvisoCPI:
		return mes, ultimo, []string{"el último CPI publicado es de " + mes}, nil
	}
	return mes, ultimo, []string{}, nil
}

// ── Descargas ───────────────────────────────────────────────────────────

func ultimaObs(obs []Obs) Obs {
	sort.Slice(obs, func(i, j int) bool {
		if obs[i].Fecha != obs[j].Fecha {
			return obs[i].Fecha < obs[j].Fecha
		}
		return obs[i].Valor < obs[j].Valor
	})
	return obs[len(obs)-1]
}

func descargarH10(m string) ([]Obs, string, error) {
	const fuente = "Reserva Federal H.10"
	t, err := get("https://www.federalreserve.gov/datadownload/Output.aspx?rel=H10&series=60f32914ab61dfab590e0e470153e3ae&lastobs=15&from=&to=&filetype=csv&label=include&layout=seriescolumn", nil)
	if err != nil {
		return nil, fuente, err
	}
	obs, err := leer(fuente, func() ([]Obs, error) { return ParseH10(t, m) })
	return obs, fuente, err
}

func tipoDeCambio(m string) (TipoDeCambio, []string, error) {
	hoy := hoyLocal()
	desde := hoy.AddDate(0, 0, -14)
	avisos := []string{}
	var obs []Obs
	var fuente string
	var err error
	desc := func(f string, url string, h map[string]string, p func(string) ([]Obs, error)) {
		fuente = f
		var t string
		if t, err = get(url, h); err == nil {
			obs, err = leer(f, func() ([]Obs, error) { return p(t) })
		}
	}
	switch tok := strings.TrimSpace(os.Getenv("BANXICO_TOKEN")); {
	case m == "MXN" && tok != "":
		desc("Banxico FIX", fmt.Sprintf("https://www.banxico.org.mx/SieAPIRest/service/v1/series/SF43718/datos/%s/%s",
			desde.Format("2006-01-02"), hoy.Format("2006-01-02")),
			map[string]string{"Bmx-Token": tok, "Accept": "application/json"}, ParseBanxico)
		if err == nil && len(obs) == 0 {
			err = fallo(5, "Banxico no devolvió datos")
		}
		if err != nil { // el mensaje nunca incluye el token: va en un encabezado
			avisos = append(avisos, fmt.Sprintf("Banxico falló (%s); se usa el H.10", err))
			obs, fuente, err = descargarH10(m)
		}
	case m == "EUR":
		desc("BCE", "https://data-api.ecb.europa.eu/service/data/EXR/D.USD.EUR.SP00.A?startPeriod="+desde.Format("2006-01-02")+
			"&format=csvdata&detail=dataonly", nil, ParseBce)
	case m == "GBP":
		desc("Banco de Inglaterra", "https://www.bankofengland.co.uk/boeapps/database/_iadb-fromshowcolumns.asp?csv.x=yes&Datefrom="+
			desde.Format("02/Jan/2006")+"&Dateto=now&SeriesCodes=XUDLUSS&CSVF=TN&UsingCodes=Y&VPD=Y&VFD=N", nil, ParseBoe)
	case m == "COP":
		desc("Banco de la República (TRM)", "https://www.datos.gov.co/resource/32sa-8pi3.json?$order=vigenciadesde%20DESC&$limit=5", nil, ParseTrm)
	default:
		obs, fuente, err = descargarH10(m)
	}
	if err != nil {
		return TipoDeCambio{}, nil, err
	}
	if len(obs) == 0 {
		return TipoDeCambio{}, nil, fallo(5, "%s no devolvió datos de %s", fuente, m)
	}
	u := ultimaObs(obs)
	av, err := ValidarTipoDeCambio(m, u.Fecha, u.Valor, fuente, hoy)
	if err != nil {
		return TipoDeCambio{}, nil, err
	}
	return TipoDeCambio{PorUSD: u.Valor, Fecha: u.Fecha, Fuente: fuente}, append(avisos, av...), nil
}

type cpiUsado struct {
	base, ultimo float64
	mes, fuente  string
	avisos       []string
}

func cpi() (cpiUsado, error) {
	intentos := []struct {
		fuente, url string
		parser      func(string) (map[string]float64, error)
	}{
		{"FRED CPIAUCNS", "https://fred.stlouisfed.org/graph/fredgraph.csv?id=CPIAUCNS&cosd=2025-01-01", ParseFred},
		{"BLS CUUR0000SA0", fmt.Sprintf("https://api.bls.gov/publicAPI/v1/timeseries/data/CUUR0000SA0?startyear=2025&endyear=%d", time.Now().Year()), ParseBls},
	}
	var errores []string
	for _, in := range intentos {
		t, err := get(in.url, nil)
		var serie map[string]float64
		if err == nil {
			serie, err = leer(in.fuente, func() (map[string]float64, error) { return in.parser(t) })
		}
		if err == nil {
			mes, ultimo, avisos, e := ValidarCpi(serie, in.fuente, hoyLocal())
			if e == nil {
				return cpiUsado{serie[EpocaCPI], ultimo, mes, in.fuente, avisos}, nil
			}
			err = e
		}
		errores = append(errores, err.Error())
	}
	return cpiUsado{}, fallo(5, "no hay CPI de EE. UU.: %s", strings.Join(errores, " | "))
}

type TipoDeCambio struct {
	PorUSD float64 `json:"por_usd"`
	Fecha  string  `json:"fecha"`
	Fuente string  `json:"fuente"`
}

type MesValor struct {
	Mes   string  `json:"mes"`
	Valor float64 `json:"valor"`
}

type CPIUS struct {
	Base   MesValor `json:"base"`
	Usado  MesValor `json:"usado"`
	Fuente string   `json:"fuente"`
}

type Resultado struct {
	Monto        float64      `json:"monto"`
	Moneda       string       `json:"moneda"`
	JCM          float64      `json:"jcm"`
	JCMPorUnidad float64      `json:"jcm_por_unidad"`
	TipoDeCambio TipoDeCambio `json:"tipo_de_cambio"`
	CPIUS        CPIUS        `json:"cpi_us"`
	Avisos       []string     `json:"avisos"`
	PoweredBy    string       `json:"powered_by"`
}

// Convertir: monto nominal → JCM, con todo lo necesario para auditar el resultado.
func Convertir(monto float64, moneda string) (*Resultado, error) {
	if math.IsNaN(monto) || math.IsInf(monto, 0) || monto < 0 || monto > MaxMonto {
		return nil, fallo(64, "monto inválido: %g", monto)
	}
	m, err := ParseMoneda(moneda)
	if err != nil {
		return nil, err
	}
	c, err := cpi()
	if err != nil {
		return nil, err
	}
	tc, avisos := TipoDeCambio{PorUSD: 1, Fecha: hoyLocal().Format("2006-01-02"), Fuente: "—"}, []string{}
	if m != "USD" {
		if tc, avisos, err = tipoDeCambio(m); err != nil {
			return nil, err
		}
	}
	porUnidad := (c.base / c.ultimo) / tc.PorUSD
	return &Resultado{
		Monto: monto, Moneda: m, JCM: monto * porUnidad, JCMPorUnidad: porUnidad, TipoDeCambio: tc,
		CPIUS:  CPIUS{MesValor{EpocaCPI, c.base}, MesValor{c.mes, c.ultimo}, c.fuente},
		Avisos: append(append([]string{}, c.avisos...), avisos...), PoweredBy: PoweredBy,
	}, nil
}

// ── CLI ─────────────────────────────────────────────────────────────────

const uso = "uso: ratesjos <monto> <moneda> [--json]   ej. ratesjos 200 MXN\n     ratesjos --monedas | --version\n" +
	"códigos: 0 listo · 4 moneda no soportada · 5 fuente no disponible o dato inválido · 64 uso"

var reNoBandera = regexp.MustCompile(`^-?\d`)

func fmtNum(v float64, dec int) string {
	s := strconv.FormatFloat(v, 'f', dec, 64)
	ent, frac, _ := strings.Cut(s, ".")
	var b strings.Builder
	for i, ch := range ent {
		if i > 0 && (len(ent)-i)%3 == 0 {
			b.WriteByte(',')
		}
		b.WriteRune(ch)
	}
	if frac != "" {
		b.WriteString("." + frac)
	}
	return b.String()
}

func run(argv []string, stdout, stderr io.Writer) (codigo int) {
	defer func() { // última red: nunca un stack trace al usuario
		if r := recover(); r != nil {
			fmt.Fprintln(stderr, "ratesjos: error interno; repórtalo en github.com/josfox-jos/rates.jos")
			codigo = 5
		}
	}()
	banderas, args := map[string]bool{}, []string{}
	for _, a := range argv {
		if strings.HasPrefix(a, "-") && !reNoBandera.MatchString(a[1:]) {
			switch a {
			case "--json", "--monedas", "--version", "--help", "-h":
				banderas[a] = true
			default:
				fmt.Fprintf(stderr, "ratesjos: opción desconocida %s\n%s\n", limpio(a, 30), uso)
				return 64
			}
		} else {
			args = append(args, a)
		}
	}
	switch {
	case banderas["--help"] || banderas["-h"]:
		fmt.Fprintln(stdout, uso)
		return 0
	case banderas["--version"]:
		fmt.Fprintln(stdout, Nombre+" "+Version)
		return 0
	case banderas["--monedas"]:
		fmt.Fprintln(stdout, strings.Join(Monedas, " "))
		return 0
	case len(args) != 2:
		fmt.Fprintln(stderr, uso)
		return 64
	}
	monto, err := ParseMonto(args[0])
	var r *Resultado
	if err == nil {
		r, err = Convertir(monto, args[1])
	}
	if err != nil {
		var re *RatesError
		if errors.As(err, &re) {
			fmt.Fprintln(stderr, "ratesjos: "+re.Msg)
			return re.Codigo
		}
		fmt.Fprintln(stderr, "ratesjos: error interno; repórtalo en github.com/josfox-jos/rates.jos")
		return 5
	}
	for _, a := range r.Avisos {
		fmt.Fprintln(stderr, "ratesjos: aviso: "+a)
	}
	if banderas["--json"] {
		enc := json.NewEncoder(stdout)
		enc.SetEscapeHTML(false)
		_ = enc.Encode(r)
		return 0
	}
	t, c := r.TipoDeCambio, r.CPIUS
	fmt.Fprintf(stdout, "%s %s = %s JCM\n", fmtNum(r.Monto, 2), r.Moneda, fmtNum(r.JCM, 2))
	if r.Moneda != "USD" {
		fmt.Fprintf(stdout, "  tipo de cambio %s %s/USD · %s · %s\n", fmtNum(t.PorUSD, 4), r.Moneda, t.Fuente, t.Fecha)
	}
	g := func(v float64) string { return strconv.FormatFloat(v, 'f', -1, 64) }
	fmt.Fprintf(stdout, "  CPI-US %s %s vs %s %s · %s\n", c.Usado.Mes, g(c.Usado.Valor), c.Base.Mes, g(c.Base.Valor), c.Fuente)
	fmt.Fprintf(stdout, "  %s · %s\n", Nombre, r.PoweredBy)
	return 0
}

func main() {
	os.Exit(run(os.Args[1:], os.Stdout, os.Stderr))
}
