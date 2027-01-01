# HEMS – Systemübersicht, Entscheidungslogik und Prioritäten

**Version:** 0.9.14  
**Geltungsbereich:** `custom_components/home_energy_manager`

## 0.9.14 – Fronius-Standby nur noch Diagnose

- Der Global Optimizer ist alleinige Steuerinstanz, solange er aktiviert ist. Seine Rückgabe an die native Fronius-Eigenverbrauchsregelung darf nicht durch den Legacy-Regler überschrieben werden.
- Die Entladegrenze nutzt eine Ein-/Ausschalthysterese. Bei weiter bestehendem Bedarf wird die Rücknahme der erzwungenen Entladeleistung begrenzt; im Erholungsband bleibt nur eine geringe Restfreigabe, bevor native Regelung übernimmt.
- Der Legacy-Regler besitzt eine eigene SoC-/Prognose-Hysterese und gibt Speicherentladeleistung stufenweise frei. Beim Wechsel zum Global Optimizer werden aktive Legacy-Grenzwerte vor der Übernahme zurückgesetzt.
- WChaMax wird automatisch am gleichen Fronius-Wechselrichter erkannt. Die bestehende Datenqualitätsdiagnose zeigt Status, Entity-ID, Referenzleistung, Alter und Fehlergrund ohne zusätzliche Konfigurationsfelder oder Sensoren.
- Das native Fronius-BatteryStandby-Signal wird nur diagnostisch ausgewertet. Es darf einen fehlenden oder veralteten Batterieleistungswert niemals durch 0 W ersetzen. Bei veralteter/fehlender Leistung bleibt der Wert unbekannt und die Live-GO-E-Telemetrie wird aus Sicherheitsgründen blockiert.
- Ein Widerspruch zwischen Standby-Flag und frischer Batterieleistung wird als Hinweis am Batterieleistungs-Diagnoseeintrag ausgewiesen, ohne den gültigen Leistungsmesswert als fehlerhafte Quelle zu klassifizieren.

## 0.9.13 – Fronius-Standby-Plausibilität (historisch)

- Ein frischer Batterieleistungswert mit mehr als 100 W Betrag wird als Diagnosekonflikt markiert, wenn Fronius gleichzeitig einen frischen Standby-Zustand bestätigt.
- Der gemessene Leistungswert bleibt unverändert erhalten und wird weiterhin für die Energiebilanz verwendet.
- Der Konflikt wird im bestehenden Datenqualitätsstatus und in den Diagnoseattributen sichtbar; es entstehen keine zusätzlichen Sensorentitäten oder Konfigurationsoptionen.

## 0.9.11 – Belastbarer dynamischer Reserva-Forecast

Der dynamische Reserva-Zielwert gleicht PV-P10 und Hauslast-P90 anhand ihrer
absoluten Viertelstunden-Zeitstempel ab. Unterschiedliche Startzeitpunkte
dürfen einen exakten gemeinsamen Horizont bilden; es werden keine Werte
verschoben oder interpoliert. Verwendet wird der längste zusammenhängende,
qualitativ gültige gemeinsame Abschnitt von mindestens 24 und höchstens
72 Stunden. Schwache Lastprognose-Konfidenz, ungültige Leistungsbänder,
fehlende Slots und Zeitachsenfehler werden getrennt diagnostiziert. Fällt
die Qualität vor Ablauf der ersten 24 Stunden ab, bleibt das konfigurierte
Batterieschutzziel aktiv. Ein späterer Fehler verwirft nicht mehr einen
zuvor gültigen Abschnitt. Der dynamische Zielwert kann das konfigurierte
Schutzziel erhöhen, löst aber keine Netzladung aus.

## 0.9.10 – Frische GO-E-Force-State-Rückmeldung

Eine bestehende Reserva-first-Sperre gilt nur mit frischer nativer GO-E-Rückmeldung als bestätigt. Ist die Force-State-Entität veraltet oder nicht verfügbar, bleibt der gespeicherte Neutral-Ausgangswert erhalten. HEMS verwirft ihn nicht als vermeintliche manuelle Übersteuerung und führt keine weitere GO-E-Planumschaltung aus, bis der Zustand wieder verlässlich gelesen werden kann.

Diese Dokumentation beschreibt Datenflüsse, Lernmodule, Optimierer, Steuerpfade, Sicherheitsgrenzen und die Reihenfolge konkurrierender Ziele. Die Diagramme dokumentieren die implementierte Softwarelogik; sie beweisen keine korrekte Anlagenverdrahtung oder Hardwarevalidierung.





## 0.9.9 – Zeitstempel- und Trip-Historien-Schutz

Alle für Live-Entscheidungen verwendeten Messwerte werden nun auch auf
Zeitstempel aus der Zukunft geprüft. Mehr als 60 Sekunden Zukunftsdifferenz
führen zu einem ungültigen Messwert statt zu einem scheinbaren Alter von
0 Sekunden. Die Prüfung umfasst numerische Sensoren, Verbindungsstatus,
GO-E-Sitzungsenergie, Fronius WChaMax und den Fronius-Netzladungs-Interlock.
Eine kleine Abweichung bis 60 Sekunden wird als Uhrtoleranz akzeptiert.
Auch ein vermeintlich bereits korrekter Aktorwert wird nur dann als No-op
anerkannt, wenn der native HA-Zustand höchstens fünf Minuten alt ist. Das
gilt ebenso für dynamische GO-E-Strom-/DWO-Grenzen und den 16-A-Adapterstatus.
Nach einem Fronius-Serviceaufruf muss der offizielle Modbus-Refresh den
angeforderten Wert zurückmelden, bevor HEMS den Schreibvorgang bestätigt.

Die Mobilitätslernlogik speichert den tatsächlichen `last_changed`-Zeitpunkt
des GO-E-Verbindungsstatus getrennt vom Zeitpunkt, zu dem HEMS den Zustand
beobachtet. Dadurch werden Abfahrts- und Rückkehrzeiten auch nach verzögerter
Abfrage oder einem HA-Neustart nicht künstlich verschoben.

Eine bereits zurückgekehrte Fahrt wird zudem noch abgeschlossen, wenn der
neue Kilometerstand erst mit dem nächsten Absteckereignis sichtbar wird. Der
offene Rückweg wird vor dem Anlegen des nächsten Trips ausgewertet und nicht
mehr überschrieben.

Auch das Entladen der HEMS-Integration ist an die Rückstellung aller
gespeicherten GO-E- und Fronius-Ausgangswerte gebunden. Scheitert ein Restore,
bleiben die HA-Entity-Plattformen geladen. HEMS wechselt in einen
reinen Wiederherstellungsmodus: Es versucht die gespeicherten Werte erneut,
erteilt aber keine neuen Lade- oder Batterie-Steuerbefehle. Erst nach
bestätigter Rückstellung wird das Entladen freigegeben.


## 0.9.8 – Koordinierte GO-E-/Fronius-Fehlerbehandlung

Die Steuerung trennt nun den angeforderten Zustand von der tatsächlich
bestätigten Geräteübernahme. Der GO-E-Status wird vor dem Fronius-Regelzyklus
bewertet und explizit übergeben. Schlägt eine GO-E-Teiländerung fehl, werden
die gespeicherten GO-E-Ausgangswerte gemeinsam wiederhergestellt. Eine
manuelle Force-State-Einstellung bleibt unangetastet.

Bei unbestätigtem EVSE-Zustand wird die koordinierte Batterieoptimierung
vorsichtig: Keine erzwungene PV-Ladung und keine erzwungene Peak-Entladung.
Bei bestätigtem Fahrzeuganschluss und frischer Hauslastmessung darf die
Reserva höchstens die vom EV getrennte Haushaltsgrundlast decken. Bei
unbekanntem Anschluss oder fehlender/frischer Messgrundlage gilt 0 kW.

```mermaid
flowchart TD
    A[GO-E Sollwerte planen] --> B[GO-E schreiben und Readback prüfen]
    B --> C{Gesamter Zustand bestätigt?}
    C -->|Ja| D[Bestätigten EV-Zustand an Fronius übergeben]
    C -->|Nein| E[GO-E-Baselines wiederherstellen]
    E --> F{Wiederherstellung bestätigt?}
    F -->|Nein| G[Baseline Recovery sperrt neue Schreibvorgänge]
    F -->|Ja| H[EV-Zustand bleibt unbestätigt]
    H --> I{Globaloptimierer aktiv und Messwerte gültig?}
    I -->|Ja| J[Entladung nur für EV-getrennte Hauslast]
    I -->|Nein| K[Keine erzwungene Fronius-Aktion]
    D --> L[Normale gemeinsame Prioritätsentscheidung]
```

Bei einer Fronius-Rücknahme bleibt die interne Aktionskennung so lange
bestehen, bis alle ursprünglichen Sollwerte erfolgreich gelesen und
wiederhergestellt wurden. Fehler werden als Wiederherstellungsblockade
ausgewiesen. Die Softwaretests ersetzen keine Prüfung am realen GEN24,
Reserva und GO-E.

Die wirtschaftliche 24-Stunden-DP verwendet weiterhin konstante konfigurierte
Import-/Exportpreise. Ein zeitvariabler österreichischer Tarif inklusive
Netzentgelten und Leistungspreisen benötigt noch eine definierte
Tarifdatenquelle und Backtests und wird nicht aus einem Pauschalpreis
vorgetäuscht.


## 0.9.7 – Sichere Freigabe der GO-E-Reserva-Sperre

Die PV-Aufteilungsentscheidung wird jetzt vor den weiteren GO-E-Baseline- und
Ladesollwert-Schreibvorgängen angewendet. So kann ein späterer Konfigurations-
oder Schreibfehler eine bereits aktive Reserva-Vorrangregel nicht unbemerkt in
einem inkonsistenten Zustand zurücklassen. Bei fehlender GO-E-Zuordnung,
fehlendem Dienst, ungültigem/veraltetem Verbindungssignal oder ungültiger
Phasenmodus-Zuordnung versucht HEMS, eine zuvor selbst gesetzte FRC-Sperre
freizugeben. Kann der ursprüngliche Neutralzustand nicht bestätigt werden,
bleibt der Wiederherstellungsstatus erhalten und der Fehler wird explizit
gemeldet. Manuelle Force-State-Änderungen werden weiterhin respektiert.

## 0.9.6 – Prognosebasierter Vorrang für die Reserva

Der Globaloptimierer bewertet Fahrzeug und Heimspeicher nun als gemeinsame
PV-Verbraucher. Wenn der Fahrtplan keinen Ladefehlbetrag ausweist oder ein
frischer, ausschließlich für die Planung verwendeter ID.4-Snapshot das
Basisniveau bestätigt, darf das Auto PV nur dann nutzen, wenn nach konservativer
Prognose ausreichend Energie für die Reserva übrig bleibt.

Das dynamische Speicherziel ist das Maximum aus dem konfigurierten
Batterieschutzziel und dem konfigurierten Reserva-Mindestniveau zuzüglich des
größten kumulierten Energiefehlbetrags aus PV-P10 und Hauslast-P90. Die Profile
müssen zeitlich ausgerichtet sein und mindestens 24 Stunden abdecken; bis zu
72 Stunden werden verwendet, sofern beide Modelle diese Auflösung und
Datenqualität tatsächlich liefern. Auch das kurzfristige Zwei-Stunden-PV-
Fenster verwendet einen exakt gemeinsamen Zeitstempel-Überlapp; ein einzelner
unterschiedlicher Startslot wird nicht mehr als Zeitachsenfehler fehlinterpretiert. Ladeleistungsgrenze und Speicherwirkungsgrad
werden berücksichtigt, das Ziel bleibt auf 95 % begrenzt. Bei unzureichender,
veralteter oder nicht ausgerichteter 72-Stunden-Prognose bleibt das konfigurierte
Ziel maßgeblich.

Die konservative PV-Prognose der nächsten zwei Stunden bestimmt
weiterhin den dynamischen Reserva-Zielwert und unterstützt die Planung der
Batterie-Ladeleistung. Sie ist jedoch kein Nachweis dafür, dass die Reserva
diese Energie tatsächlich erhalten hat. Sobald Fahrt- und Basisfehlbetrag
bekannt null sind und der gemessene Reserva-SoC unter Ziel minus einem
Prozentpunkt liegt, erhält die Reserva Vorrang.

Dazu bleibt der GO-E im ECO-Modus, wird aber über den nativen APIv2-Selektor
**Force State = Off** vorübergehend am Laden gehindert. HEMS übernimmt diesen
Selektor nur, wenn er auf demselben physischen GO-E eindeutig gefunden,
aktiviert und aktuell Neutral (0) ist. Die Sperre bleibt bestehen, bis der
gemessene Reserva-SoC über Ziel plus einen Prozentpunkt steigt. Die
Eintritts-/Austrittshysterese von zwei Prozentpunkten verhindert Umschalten
bei kleinen SoC- oder Prognoseschwankungen; ein starker PV-Ausblick allein
gibt die Wallbox nicht frei. Der ursprüngliche Wert wird dauerhaft gesichert
und bei Fahrtladebedarf, gemessener Zielerreichung, Abstecken oder Ende der
Active-Steuerung wiederhergestellt. Bestehende manuelle Force-Off/On-
Einstellungen und spätere manuelle Änderungen werden respektiert. Der
zeitlich begrenzte 5-Minuten-Stoppservice wird nicht verwendet.

Ein bekannter Fahrtladefehlbetrag bleibt vorrangig und gibt die Wallbox frei.
Ein unbekannter oder veralteter ID.4-Snapshot gilt nicht als Nachweis eines
ausreichenden Ladestands. ID.4-SoC wird weiterhin niemals zur Live-Regelung
während des Ladens verwendet. Die vorhandenen Model-Runtime-Diagnosen zeigen
Ziel-SoC, Prognoseabdeckung, Energiefehlbetrag, PV-Aufteilung und den Zustand
des GO-E-Force-State. Es werden keine neuen Entitäten oder Konfigurationsfelder
eingeführt. Unit-Tests decken die Rechen- und Besitzlogik ab; der reale
Hardwaretest mit GEN24, Reserva und GO-E steht weiterhin aus.

## 0.9.5 – Stabilität der Geräteaktoren und feste Ladepläne

Die Steuerung sendet einen Sollwert nur noch dann, wenn sich der normalisierte
native Entitätswert tatsächlich unterscheidet. Bei Zahlen werden die aktuellen
min/max/step-Grenzen vor dem Vergleich berücksichtigt. Passende Number-, Select-
und Switch-Zustände bleiben unangetastet.

Ein bestätigter Next-Trip-Plan bleibt für dieselbe Fahrt samt eingefrorenem
Energieziel aktiv, auch wenn eine spätere Neuberechnung zwischen ECO und
Next Trip schwankt oder vorübergehend einen Default-Fallback vorschlägt.
Voraussetzung sind weiterhin ein verbundenes Fahrzeug, gültige Stromgrenzen
sowie frische Viertelstunden-Netz- und GO-E-Leistungsdaten. Die Stromgrenze
darf im gehaltenen Plan nur sinken, wenn die aktuelle Netzreserve kleiner ist;
HEMS erhöht sie nicht. Reicht die sichere Reserve nicht mehr für den kleinsten
Wallbox-Strom, wird der Plan nicht blind gehalten.

Automatische und gelernte Fahrten werden nicht mehr automatisch in Default/
Basic hochgestuft, wenn eine späte Neuberechnung die Abfahrtszeit als nicht
mehr erreichbar einstuft. Sie bleiben im sicher möglichen Next-Trip-Betrieb
und erhalten die Diagnose `deadline_at_risk`. Default/Basic ist dem explizit
priorisierten manuellen Notfall vorbehalten; die getrennte Basiswartung bleibt
eine minimale, DWO-/WH-begrenzte Ladetranche ohne künstliche Abfahrtszeit.

Der Fronius-Globaloptimierer vergleicht zuerst beide numerischen Grenzen. Sind
sie bereits richtig, werden die Freigabeschalter nicht aus- und eingeschaltet.
Nur bei einer echten Zahlenänderung werden aktive Schalter kurz deaktiviert,
die Werte angepasst und die Schalter anschließend wieder aktiviert. Eine
Ein-/Ausschalthysterese verhindert außerdem Aktionswechsel nahe den
Optimiererschwellen. GO-E-Moduswechsel werden mit Quelle, Fahrt, Strom,
Phase und Entscheidungsgrund protokolliert.

## 0.9.4 – Unabhängiges ID.4-Basisniveau

Das konfigurierbare Basisniveau ist ein eigenständiges Energieziel und kein
zweiter Ladecontroller. Standardmäßig liegt es bei 40 % und kann zwischen
20 % und 80 % eingestellt werden. Sinkt der akzeptierte ID.4-Planungs-Snapshot
mehr als einen Prozentpunkt unter das Ziel, erstellt HEMS einen flexiblen,
nicht dringlichen Wiederherstellungsplan ohne künstliche Abfahrtszeit.

Bei erwartbarem PV-Überschuss bleibt die Wallbox in ihrem nativen ECO-Modus.
Nur wenn frische PV-Prognose, konservative Haushaltslast, gemessener Export,
GO-E-Leistung und die aktuelle Viertelstunden-Netzprognose gemeinsam keinen
PV-Überschuss erwarten lassen und ausreichend Netzspielraum bestätigen, kann
HEMS eine Wartungsladung starten. Sie verwendet den kleinsten unterstützten
Ladestrom und wird durch das native GO-E-DWO-Energielimit sowie den WH-Zähler
seit dem Anstecken begrenzt. Für diese Basisladung schreibt HEMS weder Next
Trip noch dessen Stop-Zeit att. Fehlen frische oder konsistente Messwerte,
bleibt HEMS in ECO und wartet.

Auch das gemeinsame Energieziel ist physikalisch begrenzt: Basisenergie
plus Fahrtenergie kann nie mehr als die konfigurierte nutzbare Kapazität
betragen. Wenn beides nicht gleichzeitig in den Akku passt, wird das Ziel
höchstens auf 100 % gesetzt. Die Diagnose zeigt die dadurch reduzierte
effektive Basisreserve und kennzeichnet Fahrten, deren Bedarf bereits allein
die nutzbare Kapazität übersteigt; HEMS erzeugt keinen unerreichbaren
Wallbox-Energiewert.

Bei einem manuellen oder gelernten Fahrtplan addiert HEMS den
Batterieenergiebedarf der Strecke auf das Basisniveau. Das gilt auch dann,
wenn eine Basis-Erholung bereits begonnen hat: Bereits über GO-E gelieferte
Energie wird dem gespeicherten SoC-Snapshot gutgeschrieben, bevor der neue
kombinierte Fahrtplan gebildet wird. Der echte Fahrtplan behält seine
tatsächliche Abfahrtszeit und darf Next Trip verwenden. Ein dringender
Fahrt-Shortfall bleibt damit von der nicht dringlichen Basiswartung getrennt.

Der einmalige ID.4-SoC-Snapshot wird je Energieplan eingefroren. Während einer
aktiven Ladesitzung wird er nicht erneut als Live-Regelgröße gelesen. Nur der
frische und monotone GO-E-Sitzungsenergiezähler bilanziert den Fortschritt.
Ein fehlender, veralteter oder rückwärts springender Zähler beendet die
Autorisierung weiterer Wartungsenergie, bis eine konsistente Sitzung vorliegt.

```mermaid
flowchart TD
    A["ID.4 Planungs-Snapshot"] --> B{"SoC < Basisziel − 1 pp?"}
    B -- "Nein" --> C["Kein Basis-Top-up"]
    B -- "Ja" --> D["Basisenergie berechnen und Snapshot einfrieren"]
    E["Manueller / gelernter Fahrtplan"] --> F["Fahrtenergie berechnen"]
    D --> G["Basisenergie"]
    F --> H["Basisenergie + Fahrtenergie"]
    G --> I["Energieplan"]
    H --> I
    I --> J{"PV-Überschuss erwartet oder gemessen?"}
    J -- "Ja" --> K["Native go-E ECO"]
    J -- "Nein" --> L{"Frische Netz- und GO-E-Daten / Headroom OK?"}
    L -- "Nein" --> K
    L -- "Ja" --> M["DWO-begrenzte Wartung bei Mindeststrom"]
    M --> N["GO-E WH-Zähler bilanziert Energie"]
    K --> N
    N --> O{"Basis- oder Fahrtziel erreicht?"}
    O -- "Nein" --> J
    O -- "Ja" --> P["ECO / Ende der Ladetranche"]
    I --> Q["Echter Fahrtplan mit echter Abfahrt"]
    Q --> R["Next Trip; nur echte Fahrt darf att verwenden"]
```

Der vorhandene Sensor **ID.4 trip plan status** zeigt Zielniveau, kombiniertes
Energieziel, SoC-Snapshot und GO-E-basierten Wiederherstellungsfortschritt.
Es wird kein zusätzlicher Sensor für dieselben Zwischenwerte angelegt.


## 0.9.3 – Verlässlicher Modellstatus

Die Diagnose `models_ready` wird aus expliziten Bereitschaftsbedingungen pro
Modell berechnet. Ein vorhandener Kilometerstand allein aktiviert das
Mobilitätslernen nicht: Für Abfahrtsgrenzen ist die GO-E-Verbindungsentität
erforderlich. Die Diagnose zeigt Verbindungs- und Kilometerstandszuordnung
getrennt an; fehlende Verbindungsdaten werden als eigener Blockierungsgrund
ausgewiesen. Ein tatsächlich gelerntes Mobilitätsmodell (`learned`) zählt als
bereit. Die Änderung betrifft ausschließlich Diagnose und Statusanzeige.

## 0.9.2 – Ereignisbasierte Mobilitätshistorie

GO-E-Verbindungswechsel und echte Kilometerstandsänderungen werden bei jedem
15-Sekunden-Coordinator-Zyklus separat erfasst. Sie sind nicht mehr an die
fünfminütige Energielern-Stichprobe gekoppelt. Die Mobilitätsevidenz wird in
einem eigenen HA-Store unmittelbar persistiert und bei Änderungen neu bewertet.
Vorhandene Mobilitätsdaten aus der alten Rohhistorie werden migriert.
Zusätzliche Ereignisse beeinflussen weder die Haushaltslastprofile noch die
Live-Laderegelung. Der ID.4-SoC bleibt ausschließlich ein Planungs-Snapshot.

## 0.9.0 alpha – Prognosebasierte Netzgrenze für Batterieladung

Der 24-Stunden-DP-Optimierer erhält die bereits konfigurierte Netzgrenze einschließlich HEMS-Sicherheitsmarge als Zielwert für die mittlere Viertelstunden-Netzaufnahme. Eine zusätzliche Batterieladung wird in einem Slot nur zugelassen, wenn sowohl die Punktprognose als auch das konservative Last-P90-/PV-P10-Szenario unter diesem Ziel bleiben. Der Plan weist aus, wenn die Prognose trotz Ladebegrenzung darüber liegt.

Diese Prognosegrenze löst keine erzwungene Entladung aus. Die aktive Spitzenlastregelung bleibt messwertbasiert und schützt weiterhin die konfigurierte Reserva-Reserve. Damit werden Prognoseplanung und Live-Sicherheitssteuerung nicht vermischt.

## 0.8.5 – Viertelstunden-genauer Dispatch

Der Economic Dispatch veröffentlicht jetzt zusätzlich zu seiner 24-Stunden-Stundenübersicht alle 96 Viertelstunden-Sollwerte. Der Global Optimizer verwendet für die aktuelle Fronius-Entscheidung ausschließlich den ersten zeitlich passenden 15-Minuten-Wert. Ein Stundenmittel darf keine frühere oder spätere Ladeentscheidung auslösen. Fehlende, alte oder zeitlich nicht passende Viertelstundenpläne werden nicht als gültige Steuergrundlage akzeptiert.

## 0.8.4 – Gesamtlast für PV-Überschuss

Der Global Optimizer verwendet für die konservative PV-Überschussberechnung das gelernte Gesamtlastprofil einschließlich EV-Verbrauch. Die separat abgeleitete Haushaltsgrundlast bleibt ausschließlich die Bezugsgröße für die Begrenzung der Reserva-Entladung. Damit wird ein bereits ladender ID.4 nicht fälschlich als ungenutzter PV-Überschuss interpretiert.

## 0.8.3 – Verbindlichkeit des Economic Dispatch

Ein gültiger 24-Stunden-Dispatch ist für die nächste Batterie-Ladeentscheidung
verbindlich. Der erste Stunden-Sollwert wird nur übernommen, wenn sein
zeitzonenbewusster Zeitstempel mit dem validierten PV-/Last-Forecast-Horizont
übereinstimmt. Ein ausdrücklich geplanter Ladebedarf von 0 W bleibt ein
gültiger Wert und wird nicht wie ein fehlender Plan behandelt. Damit kann die
PV-Prioritätsregel keine wirtschaftliche Null-Ladeentscheidung mehr durch
einen allgemeinen Überschusswert überschreiben.

Fehlt ein Tarifplan, ist die Planung noch nicht bereit oder ist der
Stundenwert ungültig beziehungsweise zeitlich versetzt, wird dies separat als
optimizer_schedule_status ausgewiesen. Nur dann darf die bereits
sicherheitsgeprüfte PV-P10-/Last-P90-Überschusslogik als Fallback einspringen.
Der geplante Sollwert und sein Status sind in der bestehenden
Modell-Runtime-Diagnose sichtbar. Es werden weder zusätzliche Sensoren noch
weitere Konfigurationsschalter eingeführt.

## 0.8.2 – Zeitliche Absicherung des Global Optimizers

Die zweistündige PV-Prioritätsentscheidung verwendet PV-P10 und Haushaltslast-P90.
Beide Reihen müssen jetzt gültige zeitzonenbewusste Zeitstempel besitzen,
innerhalb der jeweiligen Reihe lückenlos in 15-Minuten-Schritten verlaufen und
slotweise höchstens 60 Sekunden auseinanderliegen. Außerdem werden vorhandene
Quantile auf ihre konservative Richtung geprüft (PV-P10 nicht über der
Punktprognose, Last-P90 nicht darunter).

Bei fehlenden, ungültigen, naiven oder zeitlich versetzten Prognosen wird kein
PV-Überschuss aus unterschiedlichen Zeitfenstern zusammengesetzt. Eine
bestehende Batterieschutzentscheidung bleibt verfügbar; erzwungenes
PV-Laden wird dagegen unterbunden. Die Diagnoseentscheidung enthält
`forecast_alignment_status`. Die Prüfung greift nicht in den unabhängigen
manuellen Fahrtvorrang, die gemessene Netzspitzenentscheidung oder die
Frische-/Fronius-/Baselineschutzschichten ein.

## 0.8.1 – Unsicherheitsbewusste 24-Stunden-Planung

Der Economic Dispatch verarbeitet jetzt nicht nur die mittlere Prognose,
sondern zusätzlich ein konservatives Stressszenario aus Haushaltslast-P90 und
PV-P10. Die dynamische Programmierung minimiert eine gewichtete Kombination
aus Punktprognose-Kosten und Stressszenario-Kosten sowie den Batterieverschleiß.
Das Standardgewicht von 25 % ist eine bewusst gewählte Risiko-Präferenz und
keine statistische Eintrittswahrscheinlichkeit.

Vorhandene empirische Quantile werden zeitstempelgenau übernommen. Fehlende
Werte werden nicht erfunden oder verschoben: Für einzelne fehlende Slots gilt
transparent 110 % der Last-Punktprognose beziehungsweise 85 % der PV-Prognose.
Ein vorhandenes, aber ungültiges oder invertiertes Quantil blockiert den
Wirtschaftsplan. Die Diagnose weist explizite Quantil- und Fallback-Slots aus.

Die bisherigen Punktprognose-Kosten und Einsparungen bleiben erhalten.
Stresskosten, Stress-Netzspitze und risikogewichtete Einsparungen erscheinen
getrennt in der Modell-Runtime-Diagnose und im Diagnose-Download. Der
Optimierer bleibt read-only; Aktorfreigaben und Schutzlogik werden nicht
verändert. Empirische P10/P90-Bänder sind keine garantierten Worst-Case-Grenzen.

## 0.8.0 – Einheitliche Modell-Runtime

Die Runtime-Diagnose ist unter **HEMS model runtime** zusammengefasst. Sie unterscheidet die automatische Verfügbarkeit der Basismodelle von den expliziten Freigaben für Economic Dispatch und Global Optimizer. Ein aktiviertes Modell ist nicht automatisch betriebsbereit: Datenalter, Quellenverfügbarkeit, Lernhistorie und Hardware-Interlocks bestimmen den tatsächlichen Status.

| Modell | Aktivierung | Voraussetzung für verwertbare Ergebnisse |
|---|---|---|
| PV-Prognose | Automatisch | Anlagengeometrie, Standort und Wetterdaten |
| PV-Verifikation | Automatisch | Gemessene PV-Leistung und zeitlich zuordenbare Prognosen |
| Haushaltslastlernen | Automatisch | Gültige, zeitgestempelte Lastprofile; Konfidenz wächst mit der Historie |
| Kalenderfeatures | Automatisch | HA-Zeitzone, Bundesland; optional HA-Kalender |
| Mobilitätslernen | GO-E-Verbindungsentität; Kilometerstand optional für Distanzen | Echte Verbindungsübergänge; neue, plausible Kilometerstände für abgeschlossene Strecken |
| Netzspitzenabschätzung | Automatisch | Ausreichend lückenlose 15-Minuten-Netzmessungen |
| Economic Dispatch | Shadow-Economics oder Active + Global Optimizer | Frischer Batterie-SoC, Last- und PV-Prognose mit ausreichender Lastkonfidenz |
| Global Optimizer | Explizit aktiviert, nur Active darf schreiben | Frische Telemetrie, vollständige Fronius-Zuordnung, Watchdog, Baselines und Readback |
| EV-Fahrtplanung | Automatisch bei Fahrtplan / Mobilitätsevidenz | Gültige Fahrtdaten; ID.4-SoC nur als einmaliger Planungs-Snapshot |

Die Diagnose zeigt pro Modell Aktivierung, Laufzeitstatus, Ergebnis-/Evidenzwerte und Blockierungsgrund. Monitor und Shadow bleiben schreibfrei. Die ID.4-Cloud-Telemetrie wird nicht zur laufenden EV-Regelung verwendet; diese stützt sich auf GO-E-Rückmeldungen und HEMS-eigene Messwerte.


## 1. Gesamtarchitektur

```mermaid
flowchart TD
    A["Home Assistant Entitäten<br/>Fronius · go-e · ID.4 · Wetter/Kalender"] --> B["Coordinator<br/>Mapping · Zeitstempel · Einheiten · Freshness"]
    B --> C["Energiebilanz<br/>PV + Netzbezug − Einspeisung − Batterieladung<br/>+ Batterieentladung"]
    B --> H["Rohhistorie<br/>5-Minuten-Samples · 45 Tage"]
    B --> M["Mobilitätsereignisse<br/>GO-E-Übergänge + Kilometerstandsänderungen"]
    C --> H
    H --> L1["Lastlernen<br/>15-Minuten-Profile · 730 Tage"]
    M --> L2["Mobilitätslernen<br/>persistente Ereignisfolge"]
    W["Wetter-/PV-Quellen"] --> P["PV-Prognose<br/>Wetter → Einstrahlung → PV-Leistung"]
    L1 --> F["Lastprognose<br/>P10 / P50 / P90 · 24 h bis 7 Tage"]
    P --> F2["PV-Prognoseprofil<br/>24 h"]
    F --> O["Batterie-Dispatch-Optimierer<br/>96 Zeitschritte · dynamische Programmierung"]
    F2 --> O
    L2 --> E["EV-Abfahrtsplaner"]
    E --> R["Prioritäts- und Sicherheitsentscheidung"]
    O --> D["Shadow-Ergebnis<br/>keine Gerätebefehle"]
    R --> G["Guarded Control Adapter<br/>nur Active · Baselines · Readback"]
    G --> GOE["go-e APIv2 Entitäten<br/>ECO / Next Trip / Default + DWO"]
    G --> FR["Fronius Entitäten<br/>gekoppelte Lade-/Entladeleistungsgrenzen"]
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
| `history.py` | Persistenz von Rohsamples, separater Mobilitätsereignisse, Netzintervallen, PV-Verifikation und Lastprofilen | HA Store; kein Aktor |
| `hem_core/energy.py` | Einheiten, Energiebilanz, Peak-/Energie-Helfer | Reine Berechnungen |
| `hem_core/learning.py` | Kalender-/Saison-bewusste Lastprognose | P10/P50/P90 über bis zu 672 Slots |
| `hem_core/mobility.py` | Fahrtmuster, Abfahrtszeit, Kilometerstands-Distanzen und Abfahrtsmuster | Mobilitätsplan und Evidenzzähler; read-only |
| `forecast_provider.py` | PV-Wetterquellen, Cache und Abrufzeit | Wetterprofil und Quellenstatus |
| `hem_core/solar.py` | PV-Physikmodell | AC-PV-Leistungsprognose |
| `hem_core/forecast_metrics.py` | Nachträgliche Prognoseprüfung | MAE/RMSE/Bias/WAPE; diagnostisch |
| `hem_core/control.py` | EV-Ladebedarf und legacy Batterie-Entladeempfehlung | Begrenzte Sollwertentscheidung |
| `hem_core/dispatch.py` | 24-h-Batterie-Kostenoptimierung | Shadow-Zeitplan; keine Gerätebefehle |
| `hem_core/global_optimizer.py` | Priorisierte Reserva-/EV-Dispatch-Regeln, SoC-Hysterese und Leistungsgrenzen | Reine Entscheidung; keine HA-Geräteschreibzugriffe |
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
- Die EV-Verbindungsentität wird für **historische Lernlabels** als zuletzt bekannter `on`-/`off`-Zustand verwendet; ihr Alter bleibt sichtbar. Die Live-Regelung verlangt höchstens 120 Sekunden Alter. Ist eine Verbindungsentität konfiguriert, aber stale/unknown, gilt das nicht als „Auto abgesteckt“: Bei Reserva-SoC unter dem Schutz-Ziel behandelt der Global Optimizer das Fahrzeug vorsorglich als möglicherweise verbunden und begrenzt die Batterieentladung auf 0 kW, bis Verbindungs- und Lastdaten wieder frisch sind.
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
    M -->|"Nein"| P{"Explizit priorisierte<br/>manuelle Notfahrt?"}
    P -->|"Ja"| O["Default/Basic<br/>nur manuelle Notfall-Ausnahme"]
    P -->|"Nein"| N2["Next Trip mit höchstem<br/>sicheren Strom; Ziel gefährdet"]
    I --> ECO["go-e ECO / PV-only"]
    O --> Q["DWO + GO-E WH Sitzungszähler"]
    N --> U["Live-Regelung nur GO-E + HEMS<br/>kein ID.4-Live-SoC"]
    N2 --> U
    N --> LATCH["Gleiche Fahrt: Next Trip halten;<br/>nur Strom bei Bedarf reduzieren"]
    LATCH --> U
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
- **Automatische und gelernte Fahrten** bleiben bei einer nicht mehr erreichbaren Abfahrtszeit im nativen Next Trip am höchsten sicheren Strom; HEMS markiert `deadline_at_risk`, statt selbstständig auf Default/Basic umzuschalten. Eine bereits bestätigte Next-Trip-Konfiguration bleibt für dieselbe Fahrt und dasselbe eingefrorene Energieziel erhalten, solange Verbindung, GO-E-Leistung, Viertelstunden-Netzprognose, PV-/Batterietelemetrie und Mindeststrom-Headroom frisch und sicher sind. Die Stromgrenze kann dabei nur reduziert, nie erhöht werden. Harte Datenqualitäts- und Sicherheits-Sperren haben Vorrang und lösen den Latch.
- **Default/Basic** ist als Notfall-Fallback nur einer ausdrücklich priorisierten manuellen Fahrt vorbehalten, wenn keine unterstützte Phasen-/Stromkombination das Ziel mit Zeitreserve erreicht. Der Modus wird ausschließlich durch den frischen GO-e-WH-Sitzungszähler und die native DWO-Energiekappe begrenzt. Es gibt keine Freigabe weiterer Energietranchen anhand eines VW-SoC-Reports.
- Ein separater, niedrigstromiger Default/DWO-Wartungsschritt kann für das ID.4-Basisniveau genutzt werden, sofern PV-/Netz-/GO-E-Daten frisch sind und ausreichender Netzspielraum besteht; dieser Schritt erhält keine künstliche Abfahrtszeit und schreibt kein ATT.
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

Der Fronius-Aktor hat zwei Betriebsvarianten: Mit deaktiviertem Global Optimizer
bleibt die bisherige Entlade-Schutzregel aktiv. Ist der Global Optimizer
ausdrücklich aktiviert und HEMS in **Active**, verwendet er die gekoppelte
Lade-/Entladebegrenzung. Der 24-h-DP-Fahrplan bleibt ein Schattenmodell; er
wird nicht Slot für Slot an Fronius übertragen. Er kann lediglich eine
begrenzte Dispatch-Entscheidung beeinflussen.

```mermaid
flowchart TD
    A["Active + Global optimizer aktiviert?"] -->|"Nein"| L["Legacy Entlade-Schutzregel"]
    A -->|"Ja"| B{"Manueller dringender Fahrt-Kurzbedarf?"}
    B -->|"Ja"| C["Manuelle EV-Priorität bleibt maßgeblich"]
    B -->|"Nein"| D{"Prognostizierter 15-min-Netzbezug<br/>über Sicherheitsgrenze?"}
    D -->|"Ja"| E{"SoC über gemeinsamem Ziel +2 pp<br/>und Batterieleistung frisch?"}
    E -->|"Ja"| F["Begrenzte erzwungene Entladung"]
    E -->|"Nein"| G{"Reserva unter Ziel −1 pp<br/>oder Hysterese aktiv?"}
    D -->|"Nein"| G
    G -->|"Nein"| H["Native Fronius-Eigenverbrauchsregelung"]
    G -->|"Ja"| I{"EV frisch verbunden oder<br/>Verbindungsstatus stale/unknown?"}
    I -->|"Nein"| H
    I -->|"Ja"| J{"PV P10 − Haushaltsgrundlast P90<br/>ergibt 2-h-Überschuss und kein EV-Kurzbedarf?"}
    J -->|"Ja"| K["PV-only Ladung anfordern<br/>Netzladen muss frisch OFF sein"]
    J -->|"Nein"| M["Hausgrundlast +25% erlauben;<br/>bei unsicheren Messwerten 0 kW"]
    F --> N["WChaMax + Gerätemapping + Baseline prüfen"]
    K --> N
    M --> N
    L --> O["Legacy-Entladegrenze sichern und schreiben"]
    C --> O
    N --> P["Gekoppelte Lade-/Entladegrenzen<br/>sicher setzen und rücklesen"]
    O --> Q["Bei Übergang / Disable / Unload restaurieren"]
    P --> Q
    H --> Q
```

### 10.1 Prioritäten und Sicherheitsregeln

1. **Manuelle Fahrt:** Ein bestätigter manueller Fahrt-Kurzbedarf bleibt Vorrang vor
   dem Global Dispatch. Die EV-Regelung verwendet den beim Erstellen des Plans
   gespeicherten Kurzbedarf; ein späterer ID.4-SoC-Cloudwert wird nicht als
   Live-Regelgröße nachgeführt.
2. **Netzspitze:** Unterstützungsentladung ist nur erlaubt, wenn der
   projizierte 15-Minuten-Netzbezug die konfigurierte Sicherheitsgrenze
   überschreitet, der Batterie-SoC mindestens zwei Prozentpunkte über dem
   gemeinsamen Schutz-Ziel liegt und die Batterieleistung frisch ist.
   Die konfigurierte Entladeleistung bleibt die harte Obergrenze.
3. **Reserva-Schutz bei EV:** Unterhalb Ziel −1 Prozentpunkt wird die
   Schutzregel aktiviert und erst oberhalb Ziel +1 Prozentpunkt gelöst.
   Bei bestätigter Verbindung darf die Reserva die gemessene Haushaltsgrundlast
   plus 25% Puffer versorgen. Dazu zieht HEMS frische GO-E-Ladeleistung vom
   aktuellen Gesamt-Hausverbrauch ab. Ist die Wallboxleistung oder die
   Grundlastbilanz nicht frisch, beträgt die erlaubte Entladung 0 kW.
4. **Unklarer Verbindungszustand:** Ist eine GO-E-Verbindungsentität
   konfiguriert, aber stale/unknown, gilt das nicht als „Fahrzeug abgesteckt“.
   Bei niedriger Reserva behandelt HEMS das Fahrzeug als möglicherweise
   verbunden und erlaubt vorerst 0 kW Batterieentladung. Erst ein frischer
   Status löst diese konservative Annahme auf.
5. **PV zuerst:** Liegt kein gespeicherter EV-Kurzbedarf vor und zeigt der
   konservative PV-P10- minus Haushaltsgrundlast-P90-Forecast einen Überschuss
   in den nächsten zwei Stunden, kann die Reserva diesen Überschuss vor dem
   go-e-ECO-Laden aufnehmen. Für diese Prognose wird das gelernte
   Haushaltsgrundlastprofil verwendet, nicht die Gesamtlast mit Wallboxladung.
6. **Netzladen bleibt tabu:** Eine erzwungene PV-Ladung wird nur versucht, wenn
   der native Fronius-Status „Battery grid charging“ frisch (maximal fünf
   Minuten) **OFF** meldet. HEMS ändert diesen Schalter niemals. Ein fehlender
   oder stale Status blockiert die erzwungene Ladung.
7. **Native Regelung:** Wenn keine priorisierte Sonderaktion notwendig ist,
   stellt HEMS seine temporären Begrenzungen wieder her und überlässt die
   Regelung Fronius GEN24.

### 10.2 Fronius-Schnittstelle und Baseline-Wiederherstellung

- Die gekoppelte Global-Steuerung benötigt native Lade-/Entladeleistungs-
  Entitäten und die beiden zugehörigen Freigabeschalter desselben Fronius-
  Geräts und derselben Config-Entry. Die offizielle automatische
  Power-Limit-Rückstellung muss aktiviert sein.
- Der native Sensor **Battery power limit reference (WChaMax)** wird am
  selben Wechselrichter gesucht und muss frisch (maximal 15 Minuten) sein.
  HEMS skaliert die positiven/negativen Fronius-Leistungsgrenzen anhand dieses
  Referenzwerts statt eine Nennleistung des Wechselrichters zu unterstellen.
  Der vorhandene Data-Quality-Sensor zeigt Status, Entity-ID, Messwert, Alter
  und Fehlergrund der WChaMax-Erkennung an; ein eigener Konfigurationswert ist
  nicht notwendig.
- Ist der globale Optimierer aktiv, ist seine Entscheidung einschließlich
  **native self-consumption** verbindlich. Der Legacy-Regler darf danach nicht
  nochmals dieselben Fronius-Grenzen überschreiben. Beim Wechsel aus einer
  aktiven Legacy-Entladebegrenzung restauriert HEMS zuerst die gesicherten
  Fronius-Ausgangswerte, bevor der Global Optimizer die Steuerung übernimmt.
  Der Legacy-Regler läuft ausschließlich, wenn der globale Optimierer deaktiviert ist.
- Die Spitzenentladung nutzt eine Ein-/Ausschalthysterese (0,35 kW
  Einschaltüberschreitung und 0,50 kW Rückkehrabstand). Während einer aktiven
  Spitzenentladung werden Reduktionen der Sollleistung bei weiter bestehendem
  Entladebedarf auf höchstens 1 kW je Regelzyklus begrenzt. Im Erholungsband
  verbleibt höchstens 0,2 kW Restunterstützung; bei klarer Erholung wird sie
  freigegeben. Unmittelbar notwendige Schutzaktionen bleiben davon ausgenommen.
- Im Legacy-Modus bleibt aktive Speichererhaltung über getrennte SoC- und
  Prognose-Hysteresen erhalten. Die Freigabe zur normalen Fronius-Regelung
  erfolgt stufenweise in 10-Prozentpunkten pro Zyklus; eine echte Netzspitze
  darf weiterhin sofort volle native Entladefähigkeit anfordern.
- Beim Wechsel einer erzwungenen Aktion deaktiviert HEMS beide
  Begrenzungsschalter, schreibt zuerst die gültigen positiven Obergrenzen und
  danach den erforderlichen negativen Mindestwert, aktiviert beide Schalter
  und prüft das Readback. Negative Sollwerte erzwingen die jeweilige
  Gegenrichtung; positive Sollwerte begrenzen die Maximalleistung.
- Vor der ersten Änderung werden alle Originalwerte und Schalterzustände
  gesichert. Beim Aktionswechsel, beim Verlassen von Active, bei Fehlern und
  beim Entladen der Integration werden die Originalwerte wiederhergestellt.
  Eine fehlgeschlagene Wiederherstellung blockiert weitere aktive Steuerung.
- HEMS verändert weder native Mindestreserve noch Backupreserve,
  Wechselrichter-AC-Leistungsgrenze oder den Netzladeschalter. Die
  15-Minuten-Fronius-Wächterfunktion bleibt Eigentum der offiziellen
  Fronius-Integration.

Der Global Optimizer ist damit ein **deterministischer, erklärbarer
Prioritätsregler**, kein selbstlernendes Black-Box-Modell. Lernen und
Prognosen verbessern seine Eingaben; sie ersetzen keine Schutzregeln. Vor
unbeaufsichtigtem Betrieb sind Hardware-in-the-Loop-Tests erforderlich.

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
- The PV-first decision uses the learned household **base-load** profile,
  excluding GO-E charging when the learning option is enabled. It must not use
  the all-in profile, otherwise current EV charging can hide PV surplus and
  misclassify household demand. For live household protection, GO-E power is
  always subtracted from the current derived total load when the car is
  freshly confirmed connected.
- A projected 15-minute import above the safety threshold can force discharge,
  but only with fresh battery power telemetry and SoC above target +2%. The
  configured charge/discharge kW limits are converted to WChaMax percentages
  and remain hard upper bounds.
- The 24-hour DP economic schedule is optional. When tariff prices are not
  configured, the optimizer can still make forecast-based safety and PV-first
  decisions from fresh PV, learned household base load, battery and grid data.
  If a configured GO-E connection entity is stale or unknown while the Reserva
  is below target, the actuator treats the EV as possibly connected and
  clamps battery discharge to 0 kW; stale state is never interpreted as an
  unplugged vehicle.
- The Fronius native minimum and backup reserves are not changed. Every HEMS
  setpoint is captured and restored; Fronius automatic power-limit fallback
  remains mandatory.

