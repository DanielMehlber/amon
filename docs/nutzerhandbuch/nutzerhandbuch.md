# AMON — Nutzerhandbuch

Dieses Handbuch beschreibt die Bedienung von AMON: Konfiguration, Überwachung,
Auswertung und Export. Rote Rahmen in den Abbildungen kennzeichnen die
wichtigsten Bedienelemente.

Unter Windows im Portable-Bundle lautet der Aufruf `amon.bat` statt `amon`
(gleiche Unterbefehle und Argumente).

---

## 1. Zweck

AMON überwacht den Videostream einer **statischen Szene** und erkennt nach einer
automatischen Kalibrierung Abweichungen vom Normalzustand — beispielsweise
Rauschen, Flimmern, Kontraständerungen, Veränderungen an HUD-Overlays oder
räumliche Verzerrungen. Jedes Ereignis wird mit Zeitstempel, Intensitätsverlauf
und einem GIF-Ausschnitt gespeichert und kann im Browser sowie als Export
weiterverwendet werden.

Der typische Ablauf:

1. Im Konfigurator Capture-Gerät wählen und Parameter an die Szene anpassen
2. Überwachung starten und während der Kalibrierung ungestörtes Normalverhalten sicherstellen
3. Ergebnisse im Bericht prüfen
4. Bei Bedarf HTML- oder CSV-Export erzeugen

---

## 2. Befehle

Alle Befehle werden im Bundle-Verzeichnis ausgeführt.

| Befehl | Beschreibung |
|---|---|
| `amon tune KONFIG.yaml` | Web-Konfigurator mit Live-Kalibrierungsvorschau starten (Port 5007, änderbar mit `--port`) |
| `amon monitor KONFIG.yaml` | Überwachungssitzung starten: Kalibrierung, anschließend laufende Erkennung |
| `amon report KONFIG.yaml` | Interaktiven Bericht im Browser öffnen (Port 5006) |
| `amon export KONFIG.yaml --session SITZUNG --format html` | Sitzung als HTML-Archiv mit GIFs exportieren |
| `amon export KONFIG.yaml --session SITZUNG --format html-small` | Sitzung als kleines HTML ohne GIFs exportieren |
| `amon export KONFIG.yaml --session SITZUNG --format csv` | Sitzung tabellarisch als CSV exportieren |

Weitere Optionen: `--max-frames` und Log-Level bei `monitor`, `--output` bei `export`.

---

## 3. Bereitstellung

Liegt bereits ein Portable-Bundle mit `amon.bat` (bzw. `amon` unter Linux/macOS)
vor, entfällt dieser Abschnitt — weiter mit der Konfiguration.

Steht nur der Quellcode zur Verfügung, erzeugt `scripts/bundle_portable.py` ein
lauffähiges Bundle für die **gleiche Plattform** wie der Build-Rechner
(Betriebssystem und Architektur).

**Voraussetzungen zum Bauen**

- Python 3 auf dem Build-Rechner (zum Ausführen des Skripts)
- Zugriff auf einen pip-Index (in der Regel PyPI), um Runtime-Pakete als Wheels
  zu laden (u. a. OpenCV, NumPy, Panel)
- Schreibrechte für `dist/` im Projektverzeichnis

Ohne offenen Internetzugang für CPython kann das Archiv
`cpython-3.11.*-<plattform>-install_only.tar.gz` (python-build-standalone,
Variante `install_only`) manuell beschafft und nach `dist/cache/` gelegt werden.
Anschließend erneut:

```bat
python scripts\bundle_portable.py
```

Das Skript legt unter `dist/amon-portable-…/` Interpreter, Abhängigkeiten und
Launcher ab. Auf dem Einsatzrechner ist keine separate Python-Installation
nötig.

---

## 4. Konfiguration

Das Verhalten steuert eine YAML-Datei, die an `tune`, `monitor`, `report` und
`export` übergeben wird. Für den Live-Betrieb liegt `stream.yaml` bei; für die
Einrichtung mit einer Dateiquelle `tune.yaml`. Das Capture-Gerät (**Videoquelle**)
wählen Sie im Web-Konfigurator — es muss nicht von Hand in der YAML gesetzt
werden. Beim Speichern schreibt der Konfigurator den Block `video_source` mit.
Dateiquellen bleiben der manuellen YAML vorbehalten.

### 4.1 Web-Konfigurator

Gegenüber dem alleinigen Editieren der YAML zeigt der Konfigurator die Wirkung
jedes Reglers sofort in einer Live-Kalibrierung der Quelle. Capture-Gerät,
Bildaufbereitung und Detektorparameter lassen sich so an der annotierten
Vorschau absichern, bevor eine Überwachungssitzung läuft.

```bat
amon tune stream.yaml
```

**Aufbau der Oberfläche**

1. Links: Dropdown **Videoquelle**, darunter Einstellungsgruppen mit Reglern (eigene Scrollleiste)
2. Rechts: Live-Kalibrierung mit blauen HUD-Boxen und grünen Tracking-Punkten
3. Fragezeichen neben Reglern und Videoquelle: Kurzhilfe und Konfigurationsschlüssel

![Konfigurator: Übersicht](images/01-konfigurator-uebersicht.png)

In der Abbildung:

1. Dropdown **Videoquelle** oben in den Einstellungen (markiert)
2. Reglergruppen darunter (Bildaufbereitung, HUD, Text, Tracking)
3. Live-Kalibrierung rechts mit erkanntem Overlay und Tracking-Punkten

**Videoquelle**

Ganz oben in der linken Spalte wählen Sie das **Live-Capture-Gerät** für
Vorschau und spätere Überwachung. Videodateien erscheinen hier nicht — eine
Dateiquelle setzen Sie weiterhin in der YAML (z. B. `tune.yaml`).

| Eintrag im Dropdown | Bedeutung |
|---|---|
| `Kamera 0`, `Kamera 1`, … | Erkanntes Capture-Gerät (Index) |
| `Gerät (/dev/video…)` | Gerätepfad, sofern das System ihn anbietet |

Ein Wechsel aktualisiert die Live-Vorschau sofort. **Speichern** übernimmt die
gewählte Kamera in die YAML (`video_source`). Wurde kein Gerät gewählt (z. B.
bei geladener Dateiquelle), bleibt der bestehende `video_source`-Block
unverändert. Ein Capture-Gerät kann nur von einem Prozess geöffnet werden:
eine laufende Überwachung beenden, bevor der Konfigurator dieselbe Kamera
nutzt — und umgekehrt.

**Weitere Gruppen**

| Gruppe | Wirkung |
|---|---|
| Bildaufbereitung | Größe, Helligkeit, Kontrast, Drehung — wirkt vor allen Detektoren |
| HUD-Elementerkennung | Welche hellen Bereiche zu den blauen Boxen werden |
| Texterkennung | Lesbarer Text oder Platzhalter `symbol-N` auf den Boxen |
| Hintergrund-Tracking | Grüne Punkte für die Verzerrungserkennung |

**Größen als Prozent der Breite**

Abstände und Zeichengrößen stellt der Konfigurator als **Prozent der
verarbeiteten Bildbreite** ein, nicht als feste Pixelzahl. In der
Beschriftung des Reglers steht in Klammern, wie viele Pixel das auf dem
Bild in der Vorschau gerade sind. Diese Zahl folgt der Bildgröße: 5 % von
2000 px Breite sind 100 px; nach einem Downsampling auf 50 % sind es 50 px.
In der YAML steht derselbe Anteil als Bruch: aus 5 % wird `0.05`. Die minimale
Elementgröße ist ein Anteil der Breite im Quadrat; die Klammer zeigt die
Fläche in px² auf dem aktuellen Bild und wird bei halber Breite etwa ein
Viertel.

Nach dem Anpassen der Regler aktualisiert sich die Vorschau innerhalb etwa
einer Sekunde. Speichern erfolgt über **Speichern** am Ende der linken Spalte:

![Speichern-Knopf](images/02-konfigurator-speichern.png)

In der Abbildung:

- blauer Knopf **Speichern** am Ende der Einstellungen (markiert)

Im Dialog:

1. Geladene Datei überschreiben, oder
2. unter neuem Namen speichern (Vorschlag endet typischerweise auf `-tuned.yaml`)

Beim Neuschreiben entfallen YAML-Kommentare; eine neue Datei ist daher oft die
sicherere Variante.

![Speicher-Dialog](images/03-konfigurator-dialog.png)

In der Abbildung:

- **… überschreiben** — bestehende Datei ersetzen
- Feld **Neue Datei** — Zielpfad für Speichern unter
- **Speichern unter** — unter dem angegebenen Namen schreiben

Geschrieben werden die im Konfigurator geänderten Werte — einschließlich der
gewählten **Videoquelle**. Empfindlichkeit (`tolerance`) bleibt der manuellen
YAML vorbehalten.

### 4.2 Manuelle Anpassung der YAML

Die meisten Betriebsparameter lassen sich im Konfigurator setzen. Die Tabelle
nennt Schlüssel, die weiterhin in der Datei stehen oder nur dort sinnvoll
angepasst werden:

| Schlüssel | Bedeutung |
|---|---|
| `video_source` | Live-Capture bevorzugt über Dropdown; Dateiquelle nur in der YAML |
| `video_source.config.processing_fps` | Obergrenze der an die Pipeline gelieferten FPS |
| `preprocessing.scale` / `rotate` / `brightness` / `contrast` | Bildaufbereitung (auch im Konfigurator) |
| `calibration.duration_seconds` | Dauer der automatischen Kalibrierung |
| `detectors` | Geladene Detektoren und deren Parameter |
| `aggregation.suppresses` | Ausschlusshierarchie zwischen Anomalietypen |
| `data_dir` | Ablage für Datenbank, Medien und Exporte |
| `report.port` / `report.address` | Port und Bind-Adresse der Bericht-UI |
| `export.format` | Standardformat `html`, `html-small` oder `csv` |

Die Detektorschwellwerte entstehen in der Kalibrierung. Optional steuert
`tolerance`, wie weit die Intensität darüber liegen muss — als einzelner Faktor
oder je Anomalietyp. Beispiel: `1.2` verlangt 20 % über dem kalibrierten Wert.

```yaml
detectors:
  - class: amon.detectors.temporal.TemporalDetector
    config:
      tolerance:
        noise: 1.2
        flicker: 1.0
```

---

## 5. Überwachung

Mit der freigegebenen Konfiguration starten Sie die Sitzung:

```bat
amon monitor stream.yaml
```

Zuerst folgt die **Kalibrierung**. In dieser Phase soll die Szene normales
Betriebsverhalten zeigen. Anschließend wechselt AMON selbstständig in die
laufende Erkennung. Die Sitzung endet mit dem Stream bzw. mit `Ctrl-C`;
Dauerbetrieb ist vorgesehen.

Ereignisse und Metadaten liegen unter dem konfigurierten `data_dir`
(SQLite-Datenbank); Beweis-GIFs unter `media` im Unterordner der Sitzung.
Auf der Konsole erscheinen bei Stufe `INFO` Start, der Beginn der
Kalibrierung mit ihrer Dauer, Kalibrierungsende und gemeldete Anomalien;
detailliertere Spuren schreibt die Logdatei unter `logs`.

---

## 6. Bericht

```bat
amon report stream.yaml
```

Der Bericht läuft offline im lokalen Browser. Soll die Oberfläche von anderen
Rechnern im Netz erreichbar sein, setzen Sie in der YAML `report.address` auf
`0.0.0.0`.

Oben wählen Sie die gewünschte Sitzung. Darunter stehen die Registerkarten
**Anomalies**, **Calibration** und **Export**.

![Bericht: Anomalien](images/04-bericht-anomalien.png)

In der Abbildung:

1. Register **Calibration** und **Export** (markiert)
2. Aufklappbare Ereigniszeilen (erste Zeile markiert)

### Detailansicht eines Ereignisses

Nach dem Aufklappen einer Zeile erscheinen Beweisausschnitt, Kennzahlen und
der Intensitätsverlauf:

![Anomalie-Detail](images/06-anomalie-detail.png)

In der Abbildung:

1. GIF-Ausschnitt um das Ereignis
2. Kennzahlen: Detektor, Start/Ende (relativ nach Kalibrierung und absolut), Dauer, Peak, Baseline, Threshold
3. Intensitätsplot über die Sitzungszeit, mit Start- und Endmarken und der Legende intensity, suppressed by other anomalies, calibrated baseline, threshold (baseline+tolerance)

Zum Intensitätsplot. Die Legende heißt so wie in der Oberfläche:

- **intensity** (durchgezogen, rot) = Messwert. Kontrast ist die Standardabweichung des Bildes, Größe die Fläche, Blinken die Umschaltfrequenz, Text die normierte Editierdistanz. Die Kurve kann deshalb unter der Detektionsschwelle liegen.
- **calibrated baseline** (gepunktet) = Wert aus der Kalibrierung, der Normalzustand.
- **threshold (baseline+tolerance)** = Linie, die der Messwert überschreitet. Steigt der Wert, liegt sie bei Basislinie plus Toleranz. Bei einem Abfall (Kontrast, manchmal Blinken oder Größe) liegt sie bei Basislinie minus Toleranz, damit die Kreuzung sichtbar ist. Der Legendentext bleibt derselbe.
- **suppressed by other anomalies** (rot gestrichelt) = der Messwert war schon jenseits der Schwelle, ein anderes Ereignis hat diesen Kanal aber blockiert. Häufig ist das Flicker inklusive einer kurzen Nachwirkzeit. Start und Ende sind die erste und die letzte nicht blockierte Kreuzung. Ein gestricheltes Stück davor oder danach ist diese Blockade, nicht die Abkühlzeit nach der Rückkehr auf die normale Seite der Linie.

### Register Calibration

Dieselbe Overlay-Darstellung wie in der Live-Vorschau des Konfigurators:

![Kalibrierungsbeispiel](images/05-kalibrierung-beispiel.png)

In der Abbildung:

- blaue Boxen = HUD-Elemente (erkanntes Textlabel, Blinkrate)
- grüne Punkte = Tracking für räumliche Verzerrungen
- darunter Framegröße, FPS, Elementliste und Schwellwerte

### Register Export

Darüber wählen Sie **Small HTML (no GIFs)**, **Full HTML (with GIFs)** oder
**CSV**. Das kleine HTML ersetzt jedes Beweis-GIF durch ein Standbild, auf
dem die Markierung aktiv ist und die Anomalie zu sehen ist. GIFs und Bilder
sind höchstens 400 px hoch. Ablage standardmäßig unter `data_dir/exports`.

---

## 7. Export über die Kommandozeile

Wenn Sitzungs-ID und Format bekannt sind:

```bat
amon export stream.yaml --session SITZUNGSNAME --format csv
amon export stream.yaml --session SITZUNGSNAME --format html
amon export stream.yaml --session SITZUNGSNAME --format html-small
```

| Format | Ergebnis |
|---|---|
| `html` | Eigenständiges Offline-Archiv mit GIFs (Höhe max. 400 px) |
| `html-small` | Dasselbe ohne GIFs: ein Standbild je Ereignis, Markierung aktiv |
| `csv` | Eine Zeile je Anomalie, geeignet für Tabellenkalkulation |

Mit `--output` legen Sie einen abweichenden Zielpfad fest. Die Sitzungs-ID
finden Sie im Bericht unter „Monitoring session“ sowie als Ordnername unter
`data/media`.
