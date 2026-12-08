# AMON — Funktionsspezifikation

Dieses Dokument beschreibt die geforderten Fähigkeiten der Software.
Es ist **keine Prüfvorschrift**; Abnahmeschritte werden gesondert
festgelegt.

---

## 1. Geltungsbereich und Annahmen

AMON überwacht ein Video einer **statischen Szene mit HUD-Overlays**,
kalibriert eine Baseline, erkennt Anomalien und speichert sie als
einsehbare Ereignisse.

### 1.1 Annahmen an die Szene

- Die Szene ist **statisch** (kein bewusst bewegter Bildinhalt als
  Normalzustand).
- Im Hintergrund ist **ausreichend Textur** vorhanden (z. B. Zieltafel,
  Bild), damit räumliche Veränderungen erkannt werden können.
- Zwischen HUD-Elementen und Hintergrund besteht **ausreichender
  Kontrast**, damit Overlays vom Hintergrund getrennt und gelesen
  werden können.

### 1.2 Nicht gefordert

- **Stopper / Einfrieren** des Videostreams (gleichbleibendes Standbild
  durch Stream-Ausfall) werden aufgrund der statischen Szene **nicht**
  erkannt und sind **nicht** gefordert.
- Eine **manuelle Konfiguration** einzelner HUD-Elemente (Position,
  Text, Blinken) wird **nicht** unterstützt; die Erfassung erfolgt in
  der Kalibrierung automatisch.

---

## 2. Betriebsumgebung

- Die Software ist in einer **isolierten Umgebung ohne Internetzugang**
  lauffähig (Offline-Betrieb).
- Abhängigkeiten und Ressourcen für Monitor, Report und Export müssen
  lokal verfügbar sein; ein Abruf externer CDN-/Netzressourcen ist für
  den bestimmungsgemäßen Betrieb nicht erforderlich.

---

## 3. Eingabe

Unterstützte Videoquellen:

1. **Videodatei** — voraufgezeichnete Datei (z. B. Analyse, Regression).
2. **Live-Erfassung** — Capture-Gerät / Videoeingang (z. B. USB-Adapter,
   Capture-Karte), adressiert über Geräteindex oder hostspezifischen
   Pfad.

Die Bildrate der Quelle ist konfigurierbar; die inhaltliche Erkennung setzt
die Annahmen aus Abschnitt 1 voraus.

---

## 4. Konfiguration

Für den Einsatz in unterschiedlichen Umgebungen ist eine **umfassende
Konfiguration der Detektoren und der Pipeline** erforderlich. Mindestens
müssen einstellbar sein:

### 4.1 Vorverarbeitung

- **Skalierung** der Bildgröße,
- **Kontrast** und **Helligkeit**,
- **Frame Dropping** / Begrenzung der an die Auswertung gelieferten
  Bildrate (inkl. Verwerfen überschüssiger Frames, wenn die Pipeline
  nicht mithält oder eine niedrigere Verarbeitungsrate gewählt wird).

### 4.2 Empfindlichkeit

Die aus der Kalibrierung gewonnenen **Schwellenwerte** müssen mit einem
**Faktor** (Toleranz) versehen werden können, um Überempfindlichkeit
gegenüber unkritischen Schwankungen zu vermeiden. Der Faktor kann
global oder je Anomalietyp gesetzt werden.

Weitere detektorspezifische Parameter (Suchfenster, Mindestflächen,
Unterdrückungsregeln usw.) sind konfigurierbar, soweit der Einsatzort
das verlangt.

### 4.3 Einstellung mit Rückmeldung

Die wesentlichen umgebungsabhängigen Parameter (Vorverarbeitung,
Erkennung und Textlesung der HUD-Elemente, Hintergrund-Tracking) müssen
ohne Probelauf einstellbar sein: über eine Oberfläche, die den
anliegenden Videostream fortlaufend so annotiert wie den
Kalibrierungsnachweis aus Abschnitt 5 und jede Parameteränderung
unmittelbar darin sichtbar macht. Das Ergebnis ist als
Konfigurationsdatei speicherbar.

---

## 5. Kalibrierung

Zu Beginn einer Überwachungssitzung kalibriert das System die Szene und
sammelt **Schwellenwerte**, mit denen später **Norm** und **Anomalie**
unterschieden werden.

Während der Kalibrierung:

- werden zeitliche Bildkenngrößen erfasst (u. a. **Rauschen**,
  **Flackern**), soweit für die Schwellenbildung nötig;
- werden **HUD-Elemente automatisch identifiziert**, deren Text
  **gelesen** und deren **Blinkfrequenz gemessen**;
- werden im Hintergrund **Tracking-Punkte** gesucht, die später zur
  Erkennung von Veränderungen des Hintergrundbilds dienen
  (Verschiebungen, Verzerrungen, Frame-Buffer-Korruption und ähnliche
  Störungen).

Die Kalibrierung erzeugt nachvollziehbare Nachweise (u. a. erfasste
HUD-Elemente, Tracking-Punkte, Schwellen).

---

## 6. Anomalieerkennung

### 6.1 Zeitlicher Charakter

Anomalien wirken **über einen Zeitraum**. Nicht jeder einzelne Frame
wird als eigenes Ereignis gespeichert; zusammenhängende Überschreitungen
werden zu **einem Ereignis** aggregiert.

### 6.2 Katalog der Anomalien

| Bereich | Anomalie | Bedeutung |
|--------|----------|-----------|
| Temporal | `temporal/noise` | Anhaltendes Bildrauschen |
| Temporal | `temporal/flicker` | Anhaltendes Flackern / Helligkeitsoszillation |
| Temporal | `temporal/contrast` | Anhaltende Kontrastabweichung |
| HUD | `hud/<id>/text` | Textänderung eines kalibrierten Elements |
| HUD | `hud/<id>/size` | Größenänderung |
| HUD | `hud/<id>/blink` | Änderung des Blinkverhaltens |
| HUD | `hud/<id>/missing` | Ausbleiben eines stetig sichtbaren Elements |
| HUD | `hud/<id>/new` | Neu erschienenes Overlay (Text oder Symbol) |
| Spatial | `spatial/distortion` | Lokalisierte Störung / Verzerrung des Hintergrunds |

Neu erscheinende nicht-textuelle Markierungen (z. B. Fadenkreuz, Punkt)
werden als Symbol-Overlays (`symbol-…`) geführt, nicht als falsche
Buchstaben.

`hud/<id>/position` gibt es nicht. Jedes kalibrierte Element hat einen
Mittelpunkt. `search_margin_rel` (Anteil der verarbeiteten Bildbreite,
Standard 20/1200) ist der Identitätsabstand. Bleibt der Mittelpunkt des
Labels darin, ist es dasselbe Element: Textänderung, Größenänderung und
Blinken gelten weiter. Liegt er außerhalb, ist das ursprüngliche Element
abwesend, und ein heller Fleck anderswo ist ein neues Overlay
(`hud/<slug>/new`).

Ein stetig sichtbares Element (`on_ratio` nahe 1, kein Blinker) meldet
`hud/<id>/missing`, sobald es für das Blinkfenster (Standard 2 s) fehlt.
Kürzere Lücken, auch die normale Aus-Phase eines Blinkzyklus, bleiben
ohne `missing`. Blinker melden `hud/<id>/blink`, wenn sie aufhören oder
lange genug fehlen, dass das Fenster voll wird — einschließlich langsamer
Blinker, deren kalibrierte Umschaltfrequenz unter `blink_floor` liegt
(etwa 1 Hz).

### 6.3 Unterdrückung sekundärer Effekte

Verwandte sekundäre Signale werden für die Überlappung **nicht** als eigene
Ereignisse gespeichert. `temporal/flicker` unterdrückt jeden anderen Kanal.
HUD-Elementereignisse werden während des Flackerns nicht gezählt, weil
Sichtbarkeit und Blinken bei flackerndem Bild nicht messbar sind.
`temporal/contrast` unterdrückt `hud/*` bei einem globalen
Helligkeitseinbruch aus demselben Grund. Rauschen unterdrückt HUD-Text
nicht. Die Größe eines Elements unterdrückt den Text desselben Elements.
Einen Positions-Unterdrücker gibt es nicht.

### 6.4 Korrelation und Nachweis

Zu jedem Ereignis werden mitgeschrieben:

- **Zeitstempel** (Beginn und Ende),
- **Intensität** (bezogen auf den kalibrierten Schwellenwert),

zur späteren Korrelation mit Umgebungsveränderungen.

Als Beweis dient eine **Videoaufzeichnung** (Evidenzclip) je Ereignis:

- **Markierungen** zeigen den Bereich der Anomalie;
- **Annotationen** verdeutlichen die Art der Änderung.

### 6.5 Sitzungsende

Nach Ende der Eingabe wird die Sitzung abgeschlossen. Offene Anomalien
(auch solche, die am Stream-/Dateiende noch aktiv sind) werden beendet und
nicht im Zustand „laufend“ belassen.

---

## 7. Ausgabe

1. **Live-Anwendung im Browser** — interaktive Einsicht in Sitzungen,
   Kalibrierung und Ereignisse während/nach der Überwachung.
2. **Export als HTML-Report** — eigenständige HTML-Datei zur Offline-
   Weitergabe und Archivierung der Ergebnisse.

---

## 8. Abgrenzung

Nicht Gegenstand dieser Spezifikation sind Implementierungsdetails (APIs,
Schriftarten, Puffergrößen, Logging) und interne Regressionstests. Die
in Abschnitt 4 geforderten Konfigurationsmöglichkeiten gehören zum
Funktionsumfang; konkrete Defaultwerte und Dateiformate der Konfiguration
sind Umsetzungssache.
