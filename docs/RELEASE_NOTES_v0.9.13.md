# HEMS 0.9.13

## Stabilere Reserva-Steuerung und Fronius-Diagnose

- Der globale Optimierer besitzt jetzt eindeutige Steuerhoheit. Eine bewusste
  Rückgabe an die native Fronius-Eigenverbrauchsregelung wird nicht mehr als
  Aufforderung verstanden, im selben Zyklus die Legacy-Entladeregelung
  auszuführen.
- Die Spitzenentladung verwendet getrennte Ein- und Austrittsschwellen. Eine
  aktive Entladeanforderung bleibt durch kurzfristige Schwankungen der
  15-Minuten-Prognose bestehen; solange noch Entladebedarf besteht, wird die
  Rücknahme auf höchstens 1 kW pro Regelzyklus begrenzt. Im Erholungsband bleibt
  höchstens 0,2 kW Restunterstützung bestehen und wird bei klarer Erholung
  freigegeben. Sicherheits- und Reserveaktionen behalten Vorrang.
- Auch der Legacy-Regler erhält eine SoC-/Prognose-Hysterese und gibt
  Speicherentladeleistung nach Ende einer Schutzphase stufenweise frei.
- WChaMax wird weiterhin automatisch auf demselben Fronius-Wechselrichter
  erkannt. Der bestehende Data-Quality-Sensor zeigt jetzt Erkennungsstatus,
  Entity-ID, Referenzleistung, Alter und Fehlergrund; ein manuelles
  Skalierungsfeld ist nicht erforderlich.
- Regressionstests sichern die Hysterese, die Rücknahme-Rampe und die
  Vermeidung konkurrierender Entscheidungswege ab.
