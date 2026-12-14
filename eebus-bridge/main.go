// eebus-bridge verbindet sich als Energiemanager (CEM) per EEBUS mit einem
// Wechselrichter/Speicher (z. B. Viessmann Vitocharge VX3) und stellt die
// gelesenen Werte als JSON unter http://<host>:8090/state bereit.
//
// Konfiguration über Umgebungsvariablen:
//
//	EEBUS_REMOTE_SKI  SKI des Geräts (40 Hex-Zeichen, per mDNS sichtbar)
//	EEBUS_PORT        eigener SHIP-Port (Standard 4712)
//	EEBUS_DATA        Ordner für Zertifikat und Schlüssel (Standard /data/eebus)
//	EEBUS_HTTP        HTTP-Adresse (Standard :8090)
package main

import (
	"crypto/ecdsa"
	"crypto/tls"
	"crypto/x509"
	"encoding/json"
	"encoding/pem"
	"fmt"
	"log"
	"net/http"
	"os"
	"os/signal"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"time"

	"github.com/enbility/eebus-go/api"
	"github.com/enbility/eebus-go/service"
	ucapi "github.com/enbility/eebus-go/usecases/api"
	"github.com/enbility/eebus-go/usecases/cem/vabd"
	"github.com/enbility/eebus-go/usecases/cem/vapd"
	"github.com/enbility/eebus-go/usecases/ma/mgcp"
	shipapi "github.com/enbility/ship-go/api"
	"github.com/enbility/ship-go/cert"
	spineapi "github.com/enbility/spine-go/api"
	"github.com/enbility/spine-go/model"
)

type value struct {
	V  float64   `json:"v"`
	TS time.Time `json:"ts"`
}

type entityInfo struct {
	Address string `json:"address"`
	Type    string `json:"type"`
}

type bridge struct {
	mu        sync.RWMutex
	svc       *service.Service
	ownSKI    string
	remoteSKI string
	dataDir   string
	connected bool
	pairing   string
	mdns      []shipapi.RemoteMdnsService
	entities  []entityInfo
	useCases  any
	values    map[string]value
	events    []string

	vapd ucapi.CemVAPDInterface
	vabd ucapi.CemVABDInterface
	mgcp ucapi.MaMGCPInterface
}

func env(k, def string) string {
	if v := os.Getenv(k); v != "" {
		return v
	}
	return def
}

func main() {
	dataDir := env("EEBUS_DATA", "/data/eebus")
	port, _ := strconv.Atoi(env("EEBUS_PORT", "4712"))
	b := &bridge{dataDir: dataDir, values: map[string]value{}}
	b.remoteSKI = strings.ToLower(strings.TrimSpace(os.Getenv("EEBUS_REMOTE_SKI")))
	if b.remoteSKI == "" {
		if saved, err := os.ReadFile(filepath.Join(dataDir, "remote_ski")); err == nil {
			b.remoteSKI = strings.TrimSpace(string(saved))
		}
	}

	certificate, ski, err := loadOrCreateCert(dataDir)
	if err != nil {
		log.Fatal(err)
	}
	b.ownSKI = ski
	log.Printf("Eigene SKI: %s", ski)

	cfg, err := api.NewConfiguration(
		"Heimstrom", "Heimstrom", "Heimstrom-EMS", serial(dataDir),
		[]shipapi.DeviceCategoryType{shipapi.DeviceCategoryTypeEnergyManagementSystem},
		model.DeviceTypeTypeEnergyManagementSystem,
		[]model.EntityTypeType{model.EntityTypeTypeCEM},
		port, certificate, 4*time.Second, nil, nil)
	if err != nil {
		log.Fatal(err)
	}
	cfg.SetAlternateIdentifier("Heimstrom-EMS-" + ski[:8])

	b.svc = service.NewService(cfg, b)
	b.svc.SetLogging(logger{})
	if err := b.svc.Setup(); err != nil {
		log.Fatal(err)
	}

	local := b.svc.LocalDevice().EntityForType(model.EntityTypeTypeCEM)
	b.vapd = vapd.NewVAPD(local, b.onEvent)
	b.vabd = vabd.NewVABD(local, b.onEvent)
	b.mgcp = mgcp.NewMGCP(local, b.onEvent)
	for _, uc := range []api.UseCaseInterface{b.vapd, b.vabd, b.mgcp} {
		if err := b.svc.AddUseCase(uc); err != nil {
			log.Fatal(err)
		}
	}

	if len(b.remoteSKI) == 40 {
		log.Printf("Verbinde mit Gerät SKI %s", b.remoteSKI)
		b.svc.RegisterRemoteService(shipapi.NewServiceIdentity(b.remoteSKI, "", ""))
	} else {
		log.Printf("EEBUS_REMOTE_SKI nicht gesetzt: nur Geräte-Suche (mDNS)")
	}
	if err := b.svc.Start(); err != nil {
		log.Fatal(err)
	}

	go b.pollLoop()
	go func() {
		http.HandleFunc("/state", b.handleState)
		http.HandleFunc("/remote", b.handleRemote)
		log.Fatal(http.ListenAndServe(env("EEBUS_HTTP", ":8090"), nil))
	}()

	sig := make(chan os.Signal, 1)
	signal.Notify(sig, os.Interrupt, syscall.SIGTERM)
	<-sig
	b.svc.Shutdown()
}

// ------------------------------------------------------------------ Werte lesen

type getter func(spineapi.EntityRemoteInterface) (float64, error)

func (b *bridge) set(name string, f getter, e spineapi.EntityRemoteInterface) {
	v, err := f(e)
	if err != nil {
		return
	}
	b.mu.Lock()
	b.values[name] = value{V: v, TS: time.Now().UTC()}
	b.mu.Unlock()
}

// Fragt alle Entitäten des Geräts mit allen Use-Case-Gettern ab.
// Nicht passende Entitäten liefern einen Fehler und werden ignoriert.
func (b *bridge) pollLoop() {
	for range time.Tick(5 * time.Second) {
		ski := b.remote()
		if len(ski) != 40 {
			continue
		}
		dev := b.svc.LocalDevice().RemoteDeviceForSki(ski)
		if dev == nil {
			continue
		}
		var infos []entityInfo
		for _, e := range dev.Entities() {
			infos = append(infos, entityInfo{Address: fmt.Sprint(e.Address().Entity), Type: string(e.EntityType())})

			b.set("pv_power_w", b.vapd.Power, e)
			b.set("pv_yield_wh", b.vapd.PVYieldTotal, e)
			b.set("pv_peak_w", b.vapd.PowerNominalPeak, e)

			b.set("battery_power_w", b.vabd.Power, e) // + Ladung, - Entladung
			b.set("battery_soc_pct", b.vabd.StateOfCharge, e)
			b.set("battery_charged_wh", b.vabd.EnergyCharged, e)
			b.set("battery_discharged_wh", b.vabd.EnergyDischarged, e)

			b.set("grid_power_w", b.mgcp.Power, e) // + Bezug, - Einspeisung
			b.set("grid_feedin_wh", b.mgcp.EnergyFeedIn, e)
			b.set("grid_consumed_wh", b.mgcp.EnergyConsumed, e)
		}
		b.mu.Lock()
		b.entities = infos
		b.useCases = dev.UseCases()
		b.mu.Unlock()
	}
}

func (b *bridge) onEvent(ski string, _ spineapi.DeviceRemoteInterface, entity spineapi.EntityRemoteInterface, ev api.EventType) {
	b.logEvent(fmt.Sprintf("%s entity=%v", ev, entity.Address().Entity))
}

func (b *bridge) logEvent(s string) {
	b.mu.Lock()
	defer b.mu.Unlock()
	b.events = append(b.events, time.Now().UTC().Format(time.RFC3339)+" "+s)
	if len(b.events) > 100 {
		b.events = b.events[len(b.events)-100:]
	}
}

func (b *bridge) handleState(w http.ResponseWriter, _ *http.Request) {
	b.mu.RLock()
	defer b.mu.RUnlock()
	w.Header().Set("Content-Type", "application/json")
	_ = json.NewEncoder(w).Encode(map[string]any{
		"own_ski": b.ownSKI, "remote_ski": b.remoteSKI, "connected": b.connected,
		"pairing": b.pairing, "mdns": b.mdns, "entities": b.entities,
		"use_cases": b.useCases, "values": b.values, "events": b.events,
	})
}

func (b *bridge) remote() string {
	b.mu.RLock()
	defer b.mu.RUnlock()
	return b.remoteSKI
}

// POST /remote {"ski": "<40 Hex-Zeichen>"} wählt das Gerät; leerer Wert trennt.
func (b *bridge) handleRemote(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		http.Error(w, "POST erwartet", http.StatusMethodNotAllowed)
		return
	}
	var req struct {
		SKI string `json:"ski"`
	}
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		http.Error(w, "ungültiges JSON", http.StatusBadRequest)
		return
	}
	ski := strings.ToLower(strings.TrimSpace(req.SKI))
	if ski != "" && len(ski) != 40 {
		http.Error(w, "SKI muss 40 Hex-Zeichen haben", http.StatusBadRequest)
		return
	}
	b.mu.Lock()
	old := b.remoteSKI
	b.remoteSKI, b.connected, b.pairing = ski, false, ""
	b.values, b.entities, b.useCases = map[string]value{}, nil, nil
	b.mu.Unlock()
	if old != "" && old != ski {
		b.svc.UnregisterRemoteService(shipapi.NewServiceIdentity(old, "", ""))
	}
	_ = os.WriteFile(filepath.Join(b.dataDir, "remote_ski"), []byte(ski), 0o600)
	if ski != "" {
		b.svc.RegisterRemoteService(shipapi.NewServiceIdentity(ski, "", ""))
	}
	b.logEvent("Gerät gewählt: " + ski)
	b.handleState(w, r)
}

// ------------------------------------------------------------------ ServiceReaderInterface

func (b *bridge) RemoteServiceConnected(_ api.ServiceInterface, id shipapi.ServiceIdentity) {
	b.mu.Lock()
	b.connected = true
	b.mu.Unlock()
	b.logEvent("verbunden mit " + id.SKI)
}

func (b *bridge) RemoteServiceDisconnected(_ api.ServiceInterface, id shipapi.ServiceIdentity) {
	b.mu.Lock()
	b.connected = false
	b.mu.Unlock()
	b.logEvent("getrennt von " + id.SKI)
}

func (b *bridge) VisibleRemoteMdnsServicesUpdated(_ api.ServiceInterface, entries []shipapi.RemoteMdnsService) {
	b.mu.Lock()
	b.mdns = entries
	b.mu.Unlock()
}

func (b *bridge) ServiceUpdated(id shipapi.ServiceIdentity) {}

func (b *bridge) ServicePairingDetailUpdate(id shipapi.ServiceIdentity, detail *shipapi.ConnectionStateDetail) {
	s := stateName(detail.State())
	if detail.State() == shipapi.ConnectionStateRemoteDeniedTrust && id.SKI == b.remote() {
		// Gerät vertraut uns (noch) nicht: nicht im Sekundentakt erneut anfragen.
		go func() {
			b.svc.UnregisterRemoteService(id)
			time.Sleep(30 * time.Second)
			if b.remote() == id.SKI {
				b.svc.RegisterRemoteService(shipapi.NewServiceIdentity(id.SKI, "", ""))
			}
		}()
	}
	if e := detail.Error(); e != nil {
		s += " (" + e.Error() + ")"
	}
	b.mu.Lock()
	// "abgelehnt" stehen lassen, bis sich etwas anderes als das Zurücksetzen ergibt
	keep := detail.State() == shipapi.ConnectionStateNone && strings.Contains(b.pairing, "abgelehnt")
	if id.SKI == b.remoteSKI && !keep { // b.mu ist hier bereits gesperrt
		b.pairing = s
	}
	b.mu.Unlock()
	b.logEvent("Pairing " + id.SKI + ": " + s)
}

func (b *bridge) ServiceAutoTrusted(_ api.ServiceInterface, id shipapi.ServiceIdentity) {
	b.logEvent("automatisch vertraut: " + id.SKI)
}

func (b *bridge) ServiceAutoTrustFailed(_ api.ServiceInterface, id shipapi.ServiceIdentity, reason error) {
	b.logEvent("Auto-Trust fehlgeschlagen: " + id.SKI + ": " + reason.Error())
}

func (b *bridge) ServiceAutoTrustRemoved(_ api.ServiceInterface, id shipapi.ServiceIdentity, reason string) {
	b.logEvent("Auto-Trust entfernt: " + id.SKI + ": " + reason)
}

func stateName(s shipapi.ConnectionState) string {
	names := map[shipapi.ConnectionState]string{
		shipapi.ConnectionStateNone:                   "keine Kopplung",
		shipapi.ConnectionStateQueued:                 "wartet",
		shipapi.ConnectionStateInitiated:              "Verbindungsaufbau",
		shipapi.ConnectionStateReceivedPairingRequest: "Kopplungsanfrage erhalten",
		shipapi.ConnectionStateInProgress:             "Handshake läuft",
		shipapi.ConnectionStateTrusted:                "vertraut",
		shipapi.ConnectionStatePin:                    "PIN erforderlich",
		shipapi.ConnectionStateCompleted:              "gekoppelt",
		shipapi.ConnectionStateRemoteDeniedTrust:      "vom Gerät abgelehnt (in ViGuide freigeben)",
		shipapi.ConnectionStateError:                  "Fehler",
	}
	if n, ok := names[s]; ok {
		return n
	}
	return fmt.Sprint(uint(s))
}

// ------------------------------------------------------------------ Zertifikat

func loadOrCreateCert(dir string) (tls.Certificate, string, error) {
	certFile, keyFile := filepath.Join(dir, "cert.pem"), filepath.Join(dir, "key.pem")
	if c, err := tls.LoadX509KeyPair(certFile, keyFile); err == nil {
		return c, skiOf(c), nil
	}
	if err := os.MkdirAll(dir, 0o700); err != nil {
		return tls.Certificate{}, "", err
	}
	c, err := cert.CreateCertificate("Heimstrom", "Heimstrom", "DE", "Heimstrom-EMS")
	if err != nil {
		return tls.Certificate{}, "", err
	}
	keyBytes, err := x509.MarshalECPrivateKey(c.PrivateKey.(*ecdsa.PrivateKey))
	if err != nil {
		return tls.Certificate{}, "", err
	}
	if err := os.WriteFile(certFile, pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: c.Certificate[0]}), 0o600); err != nil {
		return tls.Certificate{}, "", err
	}
	if err := os.WriteFile(keyFile, pem.EncodeToMemory(&pem.Block{Type: "EC PRIVATE KEY", Bytes: keyBytes}), 0o600); err != nil {
		return tls.Certificate{}, "", err
	}
	return c, skiOf(c), nil
}

func skiOf(c tls.Certificate) string {
	x, err := x509.ParseCertificate(c.Certificate[0])
	if err != nil {
		return ""
	}
	ski, err := cert.SkiFromCertificate(x)
	if err != nil {
		return ""
	}
	return ski
}

func serial(dir string) string {
	f := filepath.Join(dir, "serial")
	if b, err := os.ReadFile(f); err == nil {
		return strings.TrimSpace(string(b))
	}
	s := strconv.FormatInt(time.Now().UnixNano()%1e10, 10)
	_ = os.WriteFile(f, []byte(s), 0o600)
	return s
}

// ------------------------------------------------------------------ Logging

type logger struct{}

func (logger) Trace(args ...interface{})                   {}
func (logger) Tracef(format string, args ...interface{})   {}
func (logger) Debug(args ...interface{})                   {}
func (logger) Debugf(format string, args ...interface{})   {}
func (logger) Info(args ...interface{})                    { log.Println(args...) }
func (logger) Infof(format string, args ...interface{})    { log.Printf(format, args...) }
func (logger) Error(args ...interface{})                   { log.Println(append([]any{"FEHLER"}, args...)...) }
func (logger) Errorf(format string, args ...interface{})   { log.Printf("FEHLER "+format, args...) }
