# HEMS – Systemübersicht, Entscheidungslogik und Prioritäten

**Version:** 0.6.15  
**Geltungsbereich:** `custom_components/home_energy_manager`

Diese Dokumentation beschreibt Datenflüsse, Lernmodule, Optimierer, Steuerpfade, Sicherheitsgrenzen und die Reihenfolge konkurrierender Ziele. Die Diagramme dokumentieren die implementierte Softwarelogik; sie beweisen keine korrekte Anlagenverdrahtung oder Hardwarevalidierung.

## 1. Gesamtarchitektur

```mermaid
flowchart TD
    A["Home Assistant Entitäten<br/>Fronius · go-e · ID.4 · Wetter/Kalender"] --> B["Coordinator<br/>Mapping · Zeitstempel · Einheiten · Freshness"]
    B --> C["Energiebilanz<br/>PV + Netzbezug − Einspeisung − Batterieladung<br/>+ Batterieentladung"]
    B --> H["Rohhistorie<br/>5-Minuten-Samples · 45 Tage"]
    C --> H
    H --> L1["Lastlernen<br/>15-Minuten-Profile · 730 Tage"]
    H --> L2["Mobilitätslernen<br/>GO-E-An-/Abstecken + Kilometerstand"]
    W["Wetter-/PV-Quellen"] --> P["PV-Prognose<br/>Wetter → Einstrahlung → PV-Leistung"]
    L1 --> F["Lastprognose<br/>P10 / P50 / P90 · 24 h bis 7 Tage"]
    P --> F2["PV-Prognoseprofil<br/>24 h"]
    F --> O["Batterie-Dispatch-Optimierer<br/>96 Zeitschritte · dynamische Programmierung"]
    F2 --> O
    L2 --> E["EV-Abfahrtsplaner"]
    F --> E2["PV-Überschuss-/Solar-Overflow-Planer"]
    F2 --> E2
    E --> R["Prioritäts- und Sicherheitsentscheidung"]
    E2 --> R
    O --> D["Shadow-Ergebnis<br/>keine Gerätebefehle"]
    R --> G["Guarded Control Adapter<br/>nur Active · Baselines · Readback"]
    G --> GOE["go-e APIv2 Entitäten<br/>ECO / Next Trip / Default + DWO"]
    G --> FR["Fronius Entitäten<br/>Entladeleistungsbegrenzung"]
    H --> Q["Diagnose / Datenqualität"]
    L2 --> Q
    G --> Q
    O --> Q
```

Der Coordinator normalisiert Eingaben. Die reinen Kernmodule unter `hem_core/` berechnen Lern- und Planungsergebnisse ohne HA-Geräteschreibzugriffe. Der `HEMSControlAdapter` ist die einzige HEMS-Schicht, die die freigegebenen GO-e-/Fronius-Entitäten schreibt.

## 2. Modulverzeichnis

| Modul | Aufgabe | Ergebnis / Schreibrecht |
|---|---|---|
| `coordinator.py` | Datenaufnahme, Normalisierung, Aggregation und Orchestrierung | Gemeinsamer Snapshot; kein Geräteprotokoll |
| `discovery.py` | Vorschläge zur Sensorzuordnung | Vorschläge; automatische Zuordnung nur nach Opt-in |
| `history.py` | Persistenz von Rohsamples, Netzintervallen, PV-Verifikation und Lastprofilen | HA Store; kein Aktor |
| `hem_core/energy.py` | Einheiten, Energiebilanz, Peak-/Energie-Helfer | Reine Berechnungen |
| `hem_core/learning.py` | Kalender-/Saison-bewusste Lastprognose | P10/P50/P90 über bis zu 672 Slots |
| `hem_core/mobility.py` | Fahrtmuster, Abfahrtszeit, Kilometerstands-Distanzen und Abfahrtsmuster | Mobilitätsplan und Evidenzzähler; read-only |
| `forecast_provider.py` | PV-Wetterquellen, Cache und Abrufzeit | Wetterprofil und Quellenstatus |
| `hem_core/solar.py` | PV-Physikmodell | AC-PV-Leistungsprognose |
| `hem_core/forecast_metrics.py` | Nachträgliche Prognoseprüfung | MAE/RMSE/Bias/WAPE; diagnostisch |
| `hem_core/control.py` | EV-Ladeplan, Solar-Overflow und Batterie-Entladeempfehlung | Begrenzte Sollwertentscheidung |
| `hem_core/dispatch.py` | 24-h-Batterie-Kostenoptimierung | Shadow-Zeitplan; keine Gerätebefehle |
| `actuator.py` | GO-e-/Fronius-Schreiben und Wiederherstellung | Einziger HEMS-Geräteschreiber |
| `sensor.py` | Messwerte und aggregierte Diagnose | HA-Sensoren; keine Gerätebefehle |

## 3. Betriebsmodi und Schreibrechte

```mermaid
flowchart TD
    A["Coordinator-Update"] --> B{"Betriebsmodus?"}
    B -->|"Monitor"| C["Messen · Historie · Lernen"]
    B -->|"Shadow"| D["Messen · Lernen · Prognosen · Optimierung"]
    B -->|"Active"| E["Control Adapter"]
    C --> F["Keine Gerätebefehle"]
    D --> F
    E --> G{"Offene Baseline-Wiederherstellung?"}
    G -->|"Ja"| H["Wiederherstellung versuchen"]
    H --> I{"Alle Baselines bestätigt?"}
    I -->|"Nein"| J["Active-Steuerung blockieren"]
    I -->|"Ja"| K["EV-Regelkreis"]
    G -->|"Nein"| K
    K --> L["Fronius-Regelkreis<br/>mit bestätigtem EV-Ergebnis"]
    L --> M["Schreiben nur mit Mapping,<br/>frischen Daten, Bereichsprüfung,<br/>Baseline und Readback"]
```

- **Monitor:** Messung und Lernen.
- **Shadow:** zusätzlich nicht bindende Optimierungen; keine Geräteschreibvorgänge.
- **Active:** explizite Freigabe. Bei fehlerhafter oder nicht wiederherstellbarer Baseline wird die Steuerung blockiert.
- Das Fronius-Modul erhält das EV-Ergebnis im selben Coordinator-Zyklus.
- Jeder kontrollierte Sollwert benötigt eine gespeicherte Original-Baseline. Beim Verlassen von Active, bei Moduswechseln und beim Entladen werden Baselines wiederhergestellt, soweit die Geräte erreichbar sind.

## 4. Messdaten, Historie und Zeitstempel

```mermaid
flowchart TD
    A["HA State"] --> B{"Verfügbar und parsebar?"}
    B -->|"Nein"| X["null + Diagnosegrund"]
    B -->|"Ja"| C["Quellzeitstempel und Alter bestimmen"]
    C --> D{"Freshness-Grenze<br/>für Messrolle erfüllt?"}
    D -->|"Nein"| Y["Wert für Live-Berechnung sperren<br/>Diagnose: stale"]
    D -->|"Ja"| E["Einheit / Vorzeichen / Plausibilität"]
    E --> F{"Normalisierung gültig?"}
    F -->|"Nein"| X
    F -->|"Ja"| G["Coordinator-Snapshot"]
    G --> H["5-Minuten-Rohsample"]
    H --> I["45-Tage-Rohhistorie"]
    H --> J["15-Minuten-Lastprofil"]
    J --> K["730-Tage-Profilhistorie"]
```

- Ungültige oder stale Messwerte werden nicht stillschweigend zu null Watt.
- PV-Leistung bezeichnet Generatorleistung, nicht den gesamten Hybrid-Wechselrichter-AC-Ausgang.
- Hausverbrauch: `PV + Netzbezug − Netzeinspeisung − Batterieladung + Batterieentladung`. Batteriefluss wird nur durch eine frische Messung oder einen ausdrücklich bestätigten Fronius-Standby-Zustand aufgelöst.
- Die EV-Verbindungsentität wird für **historische Lernlabels** als zuletzt bekannter `on`-/`off`-Zustand verwendet. Ihr Alter wird mitprotokolliert. Das beeinflusst keine Live-Steuerfreigabe: `actuator.py` prüft die Verbindung weiterhin mit maximal 120 Sekunden Alter.
- Lastprofile werden in UTC-15-Minuten-Buckets gesammelt und für lokale Prognosen in die HA-Zeitzone konvertiert. Tagesaggregation berücksichtigt 23-/24-/25-Stunden-Tage.

## 5. Mobilitätslernen – ID.4

```mermaid
flowchart TD
    A["Historische 5-Minuten-Samples"] --> B["Samples nach timestamp sortieren"]
    B --> C["Letzten validen Kilometerstands-Update merken"]
    C --> D{"Übergang verbunden → getrennt?"}
    D -->|"Ja"| E["Abfahrtszeit + letzten Kilometerstand<br/>vor Abstecken sichern"]
    D -->|"Nein"| F{"Übergang getrennt → verbunden?"}
    E --> F
    F -->|"Ja, innerhalb 3 Tage"| G["Reconnect-Zeit merken"]
    F -->|"Nein / zu spät"| C
    G --> H{"Neuer Kilometerstands-Report<br/>mit report_at ≥ reconnect?"}
    H -->|"Nein"| I["Fahrt bleibt offen<br/>pending_return_odometer_count"]
    I --> H
    H -->|"Ja"| J["Kilometerstandsdifferenz berechnen"]
    J --> K{"Drop plausibel?<br/>1 bis 80 Prozentpunkte"}
    K -->|"Ja"| L["Completed trip +1"]
    K -->|"Nein"| M["Verwerfen + Diagnosezähler"]
    L --> N{"3 abgeschlossene Fahrten<br/>+ 3 passende Abfahrten?"}
    M --> N
    N -->|"Nein"| O["warming_up<br/>Support anzeigen"]
    N -->|"Ja"| P["Median-Verbrauch + Puffer<br/>als gelernter Zielwert"]
```

### 5.1 Lernbedingungen

1. **Abfahrt:** Wechsel des GO-e-Verbindungszustands `on → off`. Der letzte gültige Kilometerstand wird als Startwert gespeichert; sein Alter muss innerhalb der 45-Tage-Rohhistorie liegen.
2. **Rückkehr:** Wechsel `off → on` innerhalb von drei Tagen. Ein alter oder vor der Rückkehr gespeicherter Kilometerstand zählt nur als Startwert, nicht als Fahrtabschluss.
3. **Fahrtabschluss:** Erst ein valider, zeitgestempelter Kilometerstands-Report mit `reported_at >= reconnect_at` kann die Fahrt schließen. Die Kilometerstandsänderung muss zwischen 1 und 80 Prozentpunkten liegen.
4. **Lernfreigabe:** Mindestens drei passende Abfahrten und drei abgeschlossene Fahrten. Bis dahin bleibt der Status `warming_up`; einzelne Ereignisse und verworfene Distanzen werden diagnostisch gezählt.
5. **Supportdefinition:** `completed_trip_support` ist die Gesamtzahl abgeschlossener Fahrten. `matching_completed_trip_support` ist der Support für die erkannte Wochentags-/Wochenendgruppe.
6. **SoC-Rolle:** Der ID.4-SoC ist ausschließlich ein Planungs-Snapshot. Beim Erstellen einer neuen Fahrt wird er (maximal 24 Stunden alt) zusammen mit der konfigurierten nutzbaren Batteriekapazität einmalig ausgewertet. Der berechnete Wallbox-Kurzbedarf in Wh wird pro Fahrt gespeichert. Während der Ladesitzung werden spätere SoC-/Reichweiten-/Cloud-Leistungsupdates ignoriert. Der Kilometerstand dient ausschließlich dem Mobilitätslernen; Live-Regelung nutzt GO-e-Telemetrie und HEMS-eigene Mess-/Berechnungswerte.
7. **Modusunabhängigkeit:** Mobilitätsauswertung und Diagnose laufen in Monitor, Shadow und Active. Nur die eigentliche Gerätesteuerung ist auf Active beschränkt.

### 5.2 Diagnose am Sensor „ID.4-Fahrtplanung“

Ausgegeben werden Lernstatus und Grund, Sampleanzahl, Abfahrts-/Reconnect-Übergänge, Abfahrten mit Kilometerstands-Startwert, fehlende Kilometerstands-Startwerte, neue Rückkehr-Kilometerstand-Reports, offene Rückkehrmessungen sowie verworfene Kilometerstandsdifferenzen. So lässt sich erkennen, ob die Kette am Verbindungszustand oder am verzögerten VW-Kilometerstands-Report wartet.

### 5.3 Fahrtenergie und Ladebedarfsberechnung

```mermaid
flowchart TD
    A["Manuelle oder gelernte Fahrt<br/>Distanz + Abfahrtszeit"] --> B["Batteriebedarf<br/>Distanz × Verbrauch × Puffer"]
    B --> C["Einmaliger ID.4-SoC-Snapshot<br/>max. 24 h + nutzbare Kapazität"]
    C --> D{"Snapshot und Kapazität gültig?"}
    D -->|"Nein"| E["ECO / PV-Überschuss<br/>Netz-Top-up gesperrt"]
    D -->|"Ja"| F["Verfügbare Batterieenergie<br/>= Kapazität × SoC"]
    F --> G["Kurzbedarf in Batterie-Wh<br/>= max(0, Fahrtbedarf − Energie)"]
    G --> H["AC-Wh mit Ladewirkungsgrad<br/>und Puffer berechnen"]
    H --> I["Energieplan je trip_key<br/>persistieren / einfrieren"]
    I --> J{"Kurzbedarf ≤ 100 Wh?"}
    J -->|"Ja"| K["ECO – Fahrt bereits gedeckt"]
    J -->|"Nein"| L["GO-e Next Trip / DWO-Fallback"]
    L --> M["Live-Regelung ausschließlich<br/>GO-e + HEMS-Messwerte"]
```

Der SoC-Snapshot wird nur beim Erstellen eines neuen `trip_key` benutzt. Der gespeicherte Zielwert überlebt HA-Neustarts. GO-e liefert danach Sitzungsenergie, Verbindungs- und Strom-/Phasenfeedback; Netz-, PV- und Batteriefluss stammen aus HEMS-Messwerten. Kein zyklisches VW-SoC-Feedback korrigiert die laufende Ladung.

## 6. Lastlernen und Prognose

```mermaid
flowchart TD
    A["Valide Hauslast-Samples"] --> B["UTC 15-Minuten-Profile"]
    B --> C["HA lokale Kalenderklassifikation"]
    C --> D["Pro Prognoseslot passende Historie suchen"]
    D --> E["Gleiche Tagesklasse + Saison bevorzugen"]
    E --> F["Fallback: Tagesklasse / Arbeitstagklasse / Wochentag"]
    F --> G["Fallback: Slot aller Tage / global"]
    G --> H["Recency-Gewichtung<br/>Saison: 120 d · breit: 45 d"]
    H --> I["P10 / P50 / P90 + Support + Konfidenz"]
    I --> J["24 h / 72 h / 7 Tage"]
```

Lastprofile und Basislast (ohne EV, falls konfiguriert) werden getrennt geführt. Tagesklassen berücksichtigen österreichische Feiertage, Bundesland, Schulferien/unterrichtsfreie Tage, Wochenenden, Brückentage und einen optionalen HA-Kalender. P10/P50/P90 sind empirische Quantile, keine statistisch kalibrierten Sicherheitsgarantien.

## 7. PV-Prognose und Verifikation

```mermaid
flowchart TD
    A["Wetterquelle Helios / GeoSphere"] --> B["Cache + Quellenalter prüfen"]
    B --> C["GHI + Temperatur + Zeit"]
    C --> D["Sonnenposition / Einstrahlung auf Dachfläche"]
    D --> E["Zelltemperatur / Modulverluste"]
    E --> F["PV-DC-Leistung → AC-Verluste / Inverterlimit"]
    F --> G["Stundenprofil / P10-P50-P90"]
    G --> H["Mit realen PV-Samples vergleichen"]
    H --> I["MAE · RMSE · Bias · WAPE"]
```

Die PV-Prognose wird asynchron aktualisiert und darf den 15-Sekunden-Messzyklus nicht blockieren. Forecast-Metriken sind Diagnose-/Kalibrierungsgrundlage; automatische Residualkalibrierung ist noch nicht aktiv.

## 8. EV-Ladeentscheidung und Prioritäten

```mermaid
flowchart TD
    A["GO-E verbunden<br/>und Steuersignale frisch?"] --> B{"Manuelle Sonderfahrt?"}
    B -->|"Ja"| C["Fahrtstrecke → Batteriebedarf"]
    B -->|"Nein"| D{"Gelernte Mobilitätsplanung?"}
    D -->|"Ja"| E["Median-Abfahrt + Median-Strecke → Batteriebedarf"]
    D -->|"Nein"| I["ECO / PV-Überschuss"]
    C --> F["Einmaliger ID.4-SoC-Snapshot<br/>+ nutzbare Batteriekapazität"]
    E --> F
    F --> G{"Snapshot ≤ 24 h<br/>und Kapazität bestätigt?"}
    G -->|"Nein"| R["Grid-Top-up blockieren<br/>ECO + Diagnose"]
    G -->|"Ja"| H["Kurzbedarf = max(0, Fahrtbedarf −<br/>verfügbare Batterieenergie)"]
    H --> S{"Kurzbedarf > 100 Wh?"}
    S -->|"Nein"| I
    S -->|"Ja"| T["Wh-Ziel pro Fahrt speichern<br/>und einfrieren"]
    T --> J["Netzbewusstes Ladefenster"]
    J --> K{"Ladefenster erreicht?"}
    K -->|"Nein"| I
    K -->|"Ja"| L["Niedrigste passende Stromstärke<br/>1 Phase bevorzugt"]
    L --> M{"Next Trip kann Kurzbedarf<br/>rechtzeitig erreichen?"}
    M -->|"Ja"| N["Next Trip / Automatic Stop"]
    M -->|"Nein"| O["Default/Basic<br/>nur als Notfall-Fallback"]
    I --> P["go-e ECO / PV-only"]
    O --> Q["DWO + GO-E WH Sitzungszähler"]
    N --> U["Live-Regelung nur GO-E + HEMS<br/>kein ID.4-Live-SoC"]
```

### 8.1 Prioritätsreihenfolge

1. **Harte Sicherheitsgrenzen:** Live-Wallbox-/Adaptergrenzen, Phasenkonfiguration, gültige Steuersignale, GO-e DWO-/WH-Schutz, Fronius-Reserve und Baseline-Wiederherstellung.
2. **Manuelle Abfahrt:** höchste EV-Planungspriorität. HEMS berechnet zuerst die Batterieenergie der Strecke und zieht einmalig den aus ID.4-SoC und nutzbarer Batteriekapazität abgeleiteten gespeicherten Energieinhalt ab. Nur die daraus resultierende Differenz wird als GO-e-Wh-Ziel gespeichert. Ohne gültigen SoC-Snapshot (maximal 24 Stunden) oder konfigurierte Kapazität bleibt Grid-Top-up gesperrt.
3. **Gelernte Mobilitätsplanung:** Median-Abfahrtszeit und Median-Strecke aus GO-E-Verbindungsereignissen und Kilometerstandsänderungen. Die initiale Batterieenergie-Differenz wird mit demselben einmaligen SoC-Planungssnapshot ermittelt und pro Fahrt gespeichert.
4. **Solar-Overflow:** In v0.6.15 vorübergehend deaktiviert. Diese Zusatzfunktion benötigt eine separate Validierung der eingefrorenen Fahrtenergieplanung, GO-e-Sitzungsenergiebilanz und Batteriereserve.
5. **ECO:** Grundzustand, wenn kein gültiger Abfahrtsplan oder notwendiger Daten-/Steuerpfad vorliegt.

### 8.2 Manual Priority und Wallbox-Schutz

- Ein manueller Priority Override kann nach Erstellung des persistenten SoC-basierten Fahrtplans nur den eingefrorenen Kurzbedarf laden. Der ID.4-SoC wird während der Ladung nicht erneut gelesen. Der konfigurierte HEMS-Netzbezugs-Zielwert wird nur insoweit überschritten, wie der benötigte Mindeststrom die verifizierte Netzreserve rechnerisch übersteigt.
- Maximalstrom wird aus dynamischen go-e NumberEntity-Grenzen gelesen; ein erkannter 16-A-Adapter begrenzt auf 16 A.
- Bei einem freigegebenen Kurzbedarf wird einphasig begonnen; drei Phasen werden nur gewählt, wenn einphasiges Laden die Abfahrt mit Zeitreserve nicht mehr absichern kann. Die Stromstärke wird aus Kurzbedarf und verbleibender Zeit berechnet.
- Default/Basic wird nur verwendet, wenn Next Trip das Ziel selbst mit maximalem verifiziertem Strom nicht mehr rechtzeitig erreichen kann. Default/Basic wird ausschließlich durch den frischen GO-e-WH-Sitzungszähler und die native DWO-Energiekappe begrenzt. Es gibt keine Freigabe weiterer Energietranchen anhand eines VW-SoC-Reports.
- DWO ist eine absolute Sitzungskappe gegen den GO-e-WH-Zähler seit dem Anstecken. GO-e-WH muss aktuell sein (maximal 120 Sekunden). Ohne DWO oder WH wird Default/Basic-Fallback blockiert.
- Ohne gültigen SoC-Planungssnapshot oder bestätigte nutzbare ID.4-Batteriekapazität bleibt Grid-Top-up blockiert. Der SoC wird nur beim Anlegen des Fahrtplans verwendet; nachfolgende Änderungen beeinflussen weder Zielenergie noch Live-Regelung. GO-e-WH ist die Sitzungsenergie, kein direkter Messwert des Fahrzeug-Batterieinhalts.

## 9. Batterie- und Kostenoptimierung

```mermaid
flowchart TD
    A["Opt-in: 24-h Shadow Economics"] --> B{"Modus Shadow oder Active?"}
    B -->|"Nein"| X["Keine Berechnung"]
    B -->|"Ja"| C["SoC ≤ 15 min<br/>Lastsample ≤ 1 h<br/>PV-Forecast ≤ 6 h"]
    C --> D{"96 Last- und 96 PV-Slots<br/>chronologisch und ausgerichtet?"}
    D -->|"Nein"| Y["Kein Plan + Fehlerstatus"]
    D -->|"Ja"| E{"Konfidenz je Lastslot<br/>mindestens 40 %?"}
    E -->|"Nein"| Z["warming_up"]
    E -->|"Ja"| F["DP über Batterie-Energiezustände"]
    F --> G["Leistung, Wirkungsgrad, Reserve,<br/>Verschleiß und End-SoC"]
    G --> H["Kostenvergleich mit<br/>No-Battery-Baseline"]
    H --> I["24-h Shadow-Zeitplan<br/>keine Geräteschreibvorgänge"]
```

Der Dispatch arbeitet mit 96 Viertelstunden-Slots und dynamischer Programmierung auf diskretisierten Energiezuständen. Er verlangt frische Batterie-SoC-, Last- und PV-Daten sowie ausreichende Lastprognose-Konfidenz. Der End-SoC darf nicht unter Start-SoC liegen; Reserve, maximale Lade-/Entladeleistung, Wirkungsgrad und Durchsatz-Verschleißkosten gehen ein.

**Statusdiagnose:** `forecast_time_mismatch` bedeutet, dass PV- und Lastprognose keinen gemeinsamen, lückenlosen 96-Slot-Zeitraum mit passenden Viertelstunden-Zeitstempeln haben. Beide Eingangsprofile werden vor der Optimierung auf einen gemeinsamen, nächsten Viertelstunden-Horizont verankert: der PV-Forecast aus den gecachten PV-Punkten, die Lastprognose per Zeitstempel-Zuordnung aus ihrem länger gecachten Profil. Es werden keine Werte verschoben oder interpoliert; fehlende Slots bleiben ein Abdeckungsproblem. `learning_warming_up` (in der Oberfläche teils als „warming up“ dargestellt) bedeutet dagegen, dass mindestens ein Lastprognose-Slot die erforderliche Mindestkonfidenz von 40 % noch nicht erreicht. Das ist ein echter Daten-/Lernreifezustand und kein Zeitachsenfehler; der Optimierer veröffentlicht dann bewusst keinen wirtschaftlichen Fahrplan.

Import-/Exportpreise sind im aktuellen Modell über 24 Stunden konstant. Monatliche Leistungspreise, Steuer-/Abgabenstufen und dynamische Tarife sind nicht vollständig modelliert. Der Optimierer berechnet einen Schattenfahrplan. Er schreibt keine Fronius-Sollwerte. Die getrennte Fronius-Schutzsteuerung begrenzt ausschließlich Entladeleistung und ist kein Ausführer des DP-Fahrplans.

## 10. Fronius-Batterie-Steuerpfad

```mermaid
flowchart TD
    A["EV-Ergebnis aus demselben Zyklus"] --> B{"Manuelle Fahrtpriorität<br/>und Default/Basic aktiv?"}
    B -->|"Ja"| C{"Batterie-SoC frisch<br/>über max(Reserve, Protect)?"}
    C -->|"Ja"| D["Entladefreigabe 100 %<br/>Baseline sichern"]
    C -->|"Nein"| E["Keine erzwungene Entladung;<br/>native Reserve maßgeblich"]
    B -->|"Nein"| F{"Grid-Projektion, PV- und<br/>Lastprognose aktuell?"}
    F -->|"Nein"| G["Fronius-Baseline wiederherstellen"]
    F -->|"Ja"| H["Peak- / Forecast-Defizit-Logik"]
    H --> I{"Peak nahe Netzlimit?"}
    I -->|"Ja"| J["Entladegrenze 100 %"]
    I -->|"Nein"| K{"PV-Defizit + SoC<br/>unter Schutz-Schwelle?"}
    K -->|"Ja"| L["Konfigurierte Saver-Grenze"]
    K -->|"Nein"| J
```

Manuelle EV-Priorität kann die Fronius-Entladeleistungsbegrenzung vorübergehend auf 100 % freigeben, aber nur oberhalb der höheren Grenze aus HEMS-Batteriereserve und Batterie-Schutz-SoC. Der EV-Regelkreis verwendet ausschließlich GO-e-Livewerte und HEMS-eigene Energie-/Zeitberechnungen; ID.4-SoC, Reichweite und Fahrzeug-Cloud-Leistungswerte sind keine Regler-Eingänge. Sie schaltet keine Backup-Funktion um und ändert weder native Batterie-Minimum-SoC- noch Netzladeparameter.

## 11. Auditbefunde in Version 0.6.15

| Befund | Auswirkung | Umsetzung |
|---|---|---|
| Mobilitätsauswertung lief bislang nur im Active-Steuerpfad | Monitor/Shadow konnten trotz vorhandener Evidenz `completed_trip_support = 0` anzeigen | Lern-Auswertung in den Coordinator verlagert; Support unabhängig von Geräteschreibrechten |
| Historische Verbindung wurde mit 120-s-Live-Freshness gelesen, Lernsample entsteht aber nur alle 300 s und ein stabiler Binary-State kann viel länger unverändert bleiben | An-/Absteckzustände konnten als `None` gespeichert werden; Übergänge gingen verloren | Historische Samples übernehmen den zuletzt gemeldeten on/off-Zustand und speichern das Alter; Live-Steuerung bleibt streng bei 120 s |
| Mobilitätsdiagnose zeigte zu wenig Gründe für fehlende Fahrtabschlüsse | Nicht erkennbar, ob Kilometerstands-Startwert oder Rückkehr-Update fehlt | Zähler für Übergänge, Kilometerstands-Support, wartende Rückkehrmessung und verworfene Streckendifferenzen |
| Manuelle Fahrt wechselte zu früh auf Default/Basic und hohe Ladeleistung | unnötige Volllast und wiederholtes Umschalten zwischen Ladezuständen | dynamische Mindeststrom-/Phasenwahl, Next Trip als Standard, Default nur bei nachgewiesener Deadline-Unterdeckung, Modus-/Phasen-Latch und serialisierte Steuerdurchläufe |
| Lernfenster war mit 56 Tagen länger als die 45-Tage-Rohhistorie | irreführende Retention-Angabe | Mobilitäts-Lernfenster auf 45 Tage angeglichen |
| Architekturtext nannte für manuelle Planung teils noch 30 Minuten | Widerspruch zur implementierten 24-h-Planungsregel | Architektur-Dokument aktualisiert |

## 12. Nicht durch Softwaretests nachgewiesene Punkte

Vor produktiver Active-Nutzung muss die konkrete Anlage praktisch geprüft werden:
- ID.4: Kilometerstand steigt nach einer Fahrt plausibel an; GO-e-An-/Absteckereignisse werden mit dem passenden Start- und Rückkehrwert verknüpft, auch wenn der Kilometerstandsreport verzögert eintrifft.
- go-e: DWO ist eine absolute Wh-Sitzungskappe; WH startet pro Anstecken wie erwartet und bleibt aktuell.
- go-e: dynamische Stromgrenzen, 16-A-Adaptererkennung und tatsächlicher Phasenwechsel entsprechen dem von HA gemeldeten Zustand.
- Fronius: automatische Rückstellung/Wächterfunktion und Entladefreigabe funktionieren real; Schutz-/Backup-Reserve bleibt wirksam.
- Leistungsfluss: PV, Batterie, Netzbezug und EV-Ladung werden gegen unabhängige Messwerte plausibilisiert.

**CI-grün bedeutet Softwaretests bestanden; es bedeutet nicht Hardware-in-the-Loop validiert.**

## 13. Relevante Quellmodule

`coordinator.py` · `history.py` · `actuator.py` · `sensor.py` · `hem_core/mobility.py` · `hem_core/learning.py` · `hem_core/control.py` · `hem_core/dispatch.py` · `hem_core/solar.py` · `hem_core/forecast_metrics.py` · `hem_core/calendar_features.py`

## v0.7.0 – coordinated Reserva / EV dispatch

The Global optimizer is opt-in and requires **Active** mode. It is not the
same control as the read-only 24-hour Shadow schedule.

```mermaid
flowchart TD
    A[Fresh PV P10 forecast] --> H[Global dispatch decision]
    B[Learned household base-load P90 with confidence >=40%] --> H
    C[Quarter-hour grid projection] --> H
    D[Reserva SoC and battery power] --> H
    E[HEMS-owned EV trip shortfall] --> H
    F[24-hour DP schedule if tariff configured] --> H
    H --> I{Urgent manual trip?}
    I -->|Yes| J[Keep native EV priority]
    I -->|No| K{Grid peak and SoC above target +2%?}
    K -->|Yes| L[Force bounded battery discharge]
    K -->|No| M{EV connected and low-SoC hysteresis active?}
    M -->|Yes, conservative PV surplus| N[PV-first Reserva charge]
    M -->|Yes, no safe PV surplus| O[Block battery discharge]
    M -->|No| P[Native Fronius self-consumption]
    N --> Q[GO-E ECO sees only remaining surplus]
```

Priority details:
- EV trip energy comes from the persisted HEMS plan. The ID.4 cloud SoC is not
  sampled as live charging feedback.
- Below the existing shared `battery_protect_soc_pct` soft target (default 55%), HEMS caps battery discharge
  to the measured household base load plus a 25% margin while the EV is
  connected. This lets the Reserva supply the house but prevents extra EV
  charging from being buffered by the battery. The live controller subtracts
  fresh GO-E charging power directly from total house load, independently of
  the long-term learning option; missing/stale GO-E power or house-load data
  fail closed to 0 kW.
  Protection enters below target −1 percentage point and remains until target
  +1 percentage point to avoid oscillation. If the car has no stored energy
  shortfall and a conservative two-hour PV surplus over the learned non-EV household base load is forecast, HEMS requests
  PV-only Reserva charging before GO-E ECO can use the remaining surplus.
- Forced PV charging requires the Fronius grid-charging status entity to report
  OFF and be no older than five minutes. HEMS never changes the grid-charging
  switch. The native Fronius Battery power limit reference (WChaMax) sensor is
  automatically discovered on the same inverter and used to scale percentage
  commands; it must be enabled and fresh within 15 minutes.
- A projected 15-minute import above the safety threshold can force discharge,
  but only with fresh battery power telemetry and SoC above target +2%. The
  configured charge/discharge kW limits are converted to WChaMax percentages
  and remain hard upper bounds.
- The 24-hour DP economic schedule is optional. When tariff prices are not
  configured, the optimizer can still make forecast-based safety and PV-first
  decisions from fresh PV, learned household load, battery and grid data.
- The Fronius native minimum and backup reserves are not changed. Every HEMS
  setpoint is captured and restored; Fronius automatic power-limit fallback
  remains mandatory.

