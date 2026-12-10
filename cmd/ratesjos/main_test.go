// Pruebas sin red externa:  go test ./...
package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"reflect"
	"regexp"
	"strconv"
	"strings"
	"testing"
	"time"
)

var hoy = time.Date(2026, 12, 9, 0, 0, 0, 0, time.UTC)

func codigo(err error) int {
	var re *RatesError
	if err == nil {
		return 0
	}
	if errors.As(err, &re) {
		return re.Codigo
	}
	return -1
}

func TestParsers(t *testing.T) {
	fred, err := ParseFred("observation_date,CPIAUCNS\n2025-01-01,317.671\n2025-10-01,.\n2026-10-01,337.511\n")
	if err != nil || !reflect.DeepEqual(fred, map[string]float64{"2025-01": 317.671, "2026-10": 337.511}) {
		t.Fatalf("FRED: %v %v", fred, err)
	}
	bls, err := ParseBls(`{"status":"REQUEST_SUCCEEDED","Results":{"series":[{"data":[
		{"year":"2026","period":"M10","value":"337.511"},{"year":"2025","period":"M01","value":"317.671"},
		{"year":"2025","period":"M13","value":"320"},{"year":"2025","period":"M10","value":"-"}]}]}}`)
	if err != nil || !reflect.DeepEqual(bls, map[string]float64{"2026-10": 337.511, "2025-01": 317.671}) {
		t.Fatalf("BLS: %v %v", bls, err)
	}
	h := "\"Series Description\",\"Euro\",\"Mexican Peso\"\n\"Time Period\",\"RXI$US_N.B.EU\",\"RXI_N.B.MX\"\n2026-12-04,1.0841,19.7440\n2026-12-05,ND,ND\n"
	if mx, _ := ParseH10(h, "MXN"); !reflect.DeepEqual(mx, []Obs{{"2026-12-04", 19.744}}) {
		t.Fatalf("H10 MXN: %v", mx)
	}
	if eu, _ := ParseH10(h, "EUR"); eu[0].Valor != 1/1.0841 {
		t.Fatalf("H10 EUR: %v", eu)
	}
	if b, _ := ParseBce("TIME_PERIOD,OBS_VALUE\n2026-12-09,1.088\n"); b[0].Valor != 1/1.088 {
		t.Fatalf("BCE: %v", b)
	}
	if b, _ := ParseBoe("DATE,XUDLUSS\n08 Dec 2026,1.3012\n"); b[0].Fecha != "2026-12-08" {
		t.Fatalf("BoE: %v", b)
	}
	if tr, _ := ParseTrm(`[{"valor":"3486.37","vigenciadesde":"2026-12-10T00:00:00.000"}]`); !reflect.DeepEqual(tr, []Obs{{"2026-12-10", 3486.37}}) {
		t.Fatalf("TRM: %v", tr)
	}
	bx, _ := ParseBanxico(`{"bmx":{"series":[{"datos":[{"fecha":"09/12/2026","dato":"19.7590"},{"fecha":"10/12/2026","dato":"N/E"}]}]}}`)
	if !reflect.DeepEqual(bx, []Obs{{"2026-12-09", 19.759}}) {
		t.Fatalf("Banxico: %v", bx)
	}
}

func TestDatosHostiles(t *testing.T) {
	if tr, _ := ParseTrm(`[{"valor":"Infinity","vigenciadesde":"2026-12-10"},{"valor":"0x10","vigenciadesde":"2026-12-10"},{"valor":"NaN","vigenciadesde":"2026-12-10"}]`); len(tr) != 0 {
		t.Fatalf("aceptó %v", tr)
	}
	for nombre, f := range map[string]func() error{
		"fecha 30 feb": func() error { _, e := ParseTrm(`[{"valor":"1","vigenciadesde":"2026-02-30T00:00:00"}]`); return e },
		"escape":       func() error { _, e := ParseH10("\"Time Period\",\"RXI_N.B.MX\"\n\x1b[31m,19.7\n", "MXN"); return e },
		"FRED ajeno":   func() error { _, e := ParseFred("otra,cosa\n1,2\n"); return e },
		"BCE ajeno":    func() error { _, e := ParseBce("A,B\n1,2\n"); return e },
		"HTML":         func() error { _, e := ParseBls("<html>caído</html>"); return e },
		"Banxico {}":   func() error { _, e := ParseBanxico("{}"); return e },
		"Banxico fecha corta": func() error {
			_, e := ParseBanxico(`{"bmx":{"series":[{"datos":[{"fecha":"9/1","dato":"19"}]}]}}`)
			return e
		},
	} {
		if f() == nil {
			t.Errorf("%s: no falló", nombre)
		}
	}
	// leer convierte cualquier error o pánico en código 5
	if _, err := leer("x", func() (int, error) { panic("boom") }); codigo(err) != 5 {
		t.Errorf("pánico: %v", err)
	}
	if _, err := leer("x", func() ([]Obs, error) { return ParseTrm("{}") }); codigo(err) != 5 {
		t.Errorf("malformado: %v", err)
	}
	_, err := ParseBls(`{"status":"X","message":["\u001b]0;hack\u0007 límite"]}`)
	if err == nil || strings.Contains(err.Error(), "\x1b") {
		t.Errorf("escape en el mensaje: %q", err)
	}
}

func TestValidaciones(t *testing.T) {
	for _, c := range []struct {
		m, f string
		v    float64
		cod  int
		avs  int
	}{
		{"MXN", "2026-12-04", 1 / 19.744, 5, 0}, // invertido
		{"COP", "2026-12-04", 3.48637, 5, 0},    // en miles
		{"MXN", "2026-12-04", 19.744, 0, 0},
		{"MXN", "2026-11-20", 19.744, 0, 1},
		{"MXN", "2026-09-01", 19.744, 5, 0},
		{"MXN", "2027-01-01", 19.744, 5, 0},
	} {
		av, err := ValidarTipoDeCambio(c.m, c.f, c.v, "F", hoy)
		if codigo(err) != c.cod || len(av) != c.avs {
			t.Errorf("%v → %v %v", c, av, err)
		}
	}
	mes, v, av, err := ValidarCpi(map[string]float64{"2025-01": 317.671, "2026-10": 337.511}, "FRED", hoy)
	if err != nil || mes != "2026-10" || v != 337.511 || len(av) != 0 {
		t.Fatalf("CPI bueno: %s %v %v %v", mes, v, av, err)
	}
	for _, malo := range []map[string]float64{
		{"2025-01": 300, "2026-10": 337.511}, {"2026-10": 337.511}, {"2025-01": 317.671, "2027-03": 340},
		{"2025-01": 317.671, "2026-10": 3375.11}, {"2025-01": 317.671, "2026-01": 330},
	} {
		if _, _, _, err := ValidarCpi(malo, "FRED", hoy); codigo(err) != 5 {
			t.Errorf("CPI %v aceptado", malo)
		}
	}
	if _, _, av, _ := ValidarCpi(map[string]float64{"2025-01": 317.671, "2026-07": 335}, "FRED", hoy); len(av) != 1 {
		t.Errorf("sin aviso de CPI viejo")
	}
}

func TestMontosCompartidos(t *testing.T) {
	b, err := os.ReadFile("../../tests/casos_monto.json")
	if err != nil {
		t.Fatal(err)
	}
	var casos struct {
		Validos   map[string]float64 `json:"validos"`
		Invalidos []string           `json:"invalidos"`
	}
	if err := json.Unmarshal(b, &casos); err != nil {
		t.Fatal(err)
	}
	for texto, esperado := range casos.Validos {
		if v, err := ParseMonto(texto); err != nil || v != esperado {
			t.Errorf("%q → %v %v", texto, v, err)
		}
	}
	for _, texto := range casos.Invalidos {
		if _, err := ParseMonto(texto); codigo(err) != 64 {
			t.Errorf("%q aceptado", texto)
		}
	}
}

func TestMoneda(t *testing.T) {
	if m, _ := ParseMoneda(" mxn "); m != "MXN" {
		t.Error(m)
	}
	if _, err := ParseMoneda("XYZ"); codigo(err) != 4 {
		t.Error(err)
	}
	for _, m := range []string{"MX", "MXNN", "M1N", "", "\x1b[0m"} {
		if _, err := ParseMoneda(m); codigo(err) != 64 {
			t.Errorf("%q", m)
		}
	}
}

func TestCLI(t *testing.T) {
	for _, c := range []struct {
		args []string
		cod  int
	}{
		{[]string{"nan", "MXN"}, 64}, {[]string{"-5", "MXN"}, 64}, {[]string{"200"}, 64},
		{[]string{"200", "MXN", "--jsno"}, 64}, {[]string{"1", "XYZ"}, 4}, {[]string{"--version"}, 0},
	} {
		var out, errb bytes.Buffer
		if got := run(c.args, &out, &errb); got != c.cod {
			t.Errorf("%v → %d (%s)", c.args, got, errb.String())
		}
	}
	if fmtNum(100000, 2) != "100,000.00" || fmtNum(3486.37, 4) != "3,486.3700" || fmtNum(9.534, 2) != "9.53" {
		t.Error("fmtNum")
	}
}

// Red: un servidor TLS local hace de fuente hostil.
func TestRed(t *testing.T) {
	for _, u := range []string{"http://fred.stlouisfed.org/x", "https://evil.example/x", "https://fred.stlouisfed.org.evil.example/x", "file:///etc/passwd"} {
		if _, err := get(u, nil); codigo(err) != 5 {
			t.Errorf("%s permitido", u)
		}
	}
	srv := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/redirige":
			http.Redirect(w, r, "https://evil.example/", http.StatusFound)
		case "/gigante":
			w.Write(bytes.Repeat([]byte("x"), MaxBytes+1))
		case "/latin1":
			w.Write([]byte{0xff, 0xfe, 0x41})
		case "/caido":
			w.WriteHeader(503)
		default:
			w.Write([]byte("FEFFok"))
		}
	}))
	defer srv.Close()
	u, _ := url.Parse(srv.URL)
	Hosts[u.Hostname()] = true
	viejo, viejaPausa := cliente, pausa
	c := srv.Client()
	c.CheckRedirect = cliente.CheckRedirect
	cliente, pausa = c, func(int) {}
	defer func() { cliente, pausa = viejo, viejaPausa; delete(Hosts, u.Hostname()) }()

	if s, err := get(srv.URL+"/", nil); err != nil || s != "ok" {
		t.Errorf("normal: %q %v", s, err)
	}
	for _, p := range []string{"/redirige", "/gigante", "/latin1", "/caido"} {
		if _, err := get(srv.URL+p, nil); codigo(err) != 5 {
			t.Errorf("%s: %v", p, err)
		}
	}
}

// El cliente Go usa las mismas constantes que el de Python (y éste, las mismas que el de Node).
func TestParidadConPython(t *testing.T) {
	b, err := os.ReadFile("../../src/ratesjos/__init__.py")
	if err != nil {
		t.Fatal(err)
	}
	py := string(b)
	buscar := func(patron string) string {
		m := regexp.MustCompile(patron).FindStringSubmatch(py)
		if m == nil {
			t.Fatalf("no encontré %s", patron)
		}
		return m[1]
	}
	var bandas map[string][2]float64
	if err := json.Unmarshal([]byte(buscar(`(?m)^BANDAS = (\{.*\})$`)), &bandas); err != nil || !reflect.DeepEqual(bandas, Bandas) {
		t.Errorf("BANDAS difieren: %v", bandas)
	}
	if v, _ := strconv.ParseFloat(buscar(`(?m)^CPI_BASE = ([\d.]+)$`), 64); v != CPIBase {
		t.Errorf("CPI_BASE %v", v)
	}
	if buscar(`(?m)^_MONTO = re\.compile\(r"(.*)"\)$`) != reMonto.String() {
		t.Error("regex del monto difiere")
	}
	if buscar(`(?m)^__version__ = "(.*)"$`) != Version {
		t.Error("versión difiere")
	}
	hosts := map[string]bool{}
	for _, m := range regexp.MustCompile(`"([a-z0-9.-]+)"`).FindAllStringSubmatch(buscar(`(?s)HOSTS = \{(.*?)\}`), -1) {
		hosts[m[1]] = true
	}
	if !reflect.DeepEqual(hosts, Hosts) {
		t.Errorf("HOSTS difieren: %v", hosts)
	}
}
