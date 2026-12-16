# PV Dashboard für Windows

Eine eigenständige Windows-Anwendung zur Anzeige von Energie- und Wechselrichterdaten. Sie zeigt gespeicherte Tages- und Monatswerte, ruft auf Wunsch aktuelle Daten über das Heimnetz ab und benötigt weder Browser noch Webserver.

Die Desktop-Version befindet sich vollständig in diesem Ordner. Sie verwendet **eigene** Einstellungen und eine **eigene** SQLite-Datenbank.

## Einmalige Einrichtung

1. Installiere Python **3.11 oder neuer** für Windows. Die verwendete Kommunikationsbibliothek benötigt mindestens Python 3.11. Der Python Launcher (`py`) und Tkinter sollten mit installiert sein.
2. Öffne [das PVDashboard-Repository auf GitHub](https://github.com/RJPlog/PVDashboard), klicke auf **Code** und dann auf **Download ZIP**. Speichere die ZIP-Datei auf dem Windows-PC, der den Wechselrichter im Heimnetz erreicht.
3. Öffne im Datei-Explorer den Ordner mit der ZIP-Datei, klicke sie mit der rechten Maustaste an und wähle **Alle extrahieren**. Öffne anschließend den entpackten Ordner, normalerweise `PVDashboard-main`. Dort liegt `install.bat`; du musst keinen Ordner namens `PVDashboard` anlegen oder umbenennen.
4. Doppelklicke im entpackten Ordner auf `install.bat`. Das Skript erstellt dort die benötigte `.venv`, installiert die Abhängigkeiten über das Internet und legt die Verknüpfung **PV Dashboard** mit eigenem Icon auf dem Desktop an. Die `.venv` ist nicht im ZIP enthalten und muss nicht separat kopiert werden.
5. Starte künftig **PV Dashboard** auf dem Desktop per Doppelklick. Ein Browser oder Konsolenfenster ist dafür nicht nötig. Verschiebe oder lösche den entpackten Ordner danach nicht, da die Desktop-Verknüpfung von dort startet. Nach einem Umzug `install.bat` am neuen Ort erneut ausführen.
6. Trage im Fenster die lokale IP-Adresse des Wechselrichters ein, lasse den Port auf `8899` und klicke **IP speichern**. Über **Aktualisieren** werden der aktuelle Tag und die jüngeren historischen Zeiträume gelesen.

Die Installation braucht Python und beim ersten Einrichten Internetzugang; es handelt sich noch nicht um eine eigenständige `.exe`. Das Programm greift danach direkt im Heimnetz auf den Wechselrichter zu, nicht auf ein Herstellerportal.

Das Projekt steht unter **GPL-3.0-or-later**; der vollständige Lizenztext liegt in [LICENSE](LICENSE). Es verwendet `rctclient` 0.0.6, das unter GPL-3.0-only lizenziert ist. Weitere Angaben stehen in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Daten aus dem bisherigen Dashboard übernehmen

1. Beende möglichst das bisherige Dashboard, damit nicht beide Anwendungen gleichzeitig auf den Wechselrichter zugreifen.
2. Wähle im neuen Fenster **Datei → Vorhandene Historie importieren**.
3. Wähle die bisherige Datei `data/energy.sqlite3` aus dem Web-Dashboard-Ordner.

Die bisherige Datenbank wird nur gelesen. Fehlende Einträge werden in die neue Datenbank übernommen; bereits vorhandene Werte im Desktop-Dashboard werden **nicht** überschrieben. Die IP-Adresse wird unabhängig im neuen Fenster eingestellt.

## Nutzung

- **Aktualisieren** liest die aktuellen Tageszähler und die jüngeren Logger-Daten einmalig. Wenn bereits eine IP gespeichert ist, startet beim Öffnen des Fensters ebenfalls ein einmaliger Abruf.
- **Automatisch aktualisieren** ist standardmäßig aktiviert und liest alle zehn Minuten die aktuellen Tageswerte. Die Anzeige nennt die geplante Uhrzeit der nächsten Abfrage. Die Logger-Historie wird dabei normalerweise nicht regelmäßig neu geladen; sie bleibt der manuellen Aktualisierung beziehungsweise dem Historienimport vorbehalten.
- **Logger-Historie importieren** ruft ältere, im Wechselrichter noch verfügbare Tages- und Monatswerte ab. Das kann einige Zeit dauern.
- Heutige Tageswerte werden als **Zwischenstand** mit Abrufzeit angezeigt. Sie liegen nur bis zum Schließen des Fensters im Arbeitsspeicher; die historischen Logger-Werte bleiben separat in der Datenbank.
- **Tage** zeigt Montag bis Sonntag, **Monate** zeigt Januar bis Dezember und **Jahre** zeigt zwölf Jahresbalken als rollierenden Zeitraum. Jahreswerte werden aus den gespeicherten Monatswerten summiert.
- Über die Pfeile oder einen Klick ins Diagramm können Tag, Monat oder Jahr ausgewählt werden. Ein Datum im Format **TT.MM.JJJJ** im Feld eingeben und mit **Enter** übernehmen. **Heute** springt zum aktuellen Datum. Beim Wechsel zwischen Tagen, Monaten und Jahren bleibt das ausgewählte Datum erhalten.
- Über **Preise → Preiszeiträume verwalten ...** lassen sich beliebig viele Zeiträume für Strompreis und Einspeisevergütung unabhängig voneinander hinzufügen, bearbeiten und löschen. Start- und Enddatum gelten einschließlich; ein leeres Enddatum bedeutet unbegrenzt. Zeiträume derselben Preisart dürfen sich nicht überschneiden. Vorhandene Jahrespreise werden übernommen und beim ersten Speichern als Zeiträume in den Einstellungen abgelegt.
- Die geschätzte Einsparung wird pro Tag mit den gültigen Preisen berechnet. Für den vermiedenen Bezug werden beide PV-Strings und die Einspeisung benötigt; die Vergütung benötigt die Einspeisung. Der aktuelle Tag kann einen vorläufigen Zwischenstand enthalten. Die Berechnung verwendet weiterhin die Näherung PV-Erzeugung minus Einspeisung und berücksichtigt beispielsweise Batterieflüsse nicht gesondert.
- Fehlende Preise und Tageswerte werden im Preisfenster mit Datum angezeigt. Der Prüfzeitraum beginnt am 1. Januar des frühesten Jahres mit gespeicherten Werten oder einem Preiszeitraum und endet heute. Die Wirtschaftlichkeitsleiste zeigt die Werte für den ausgewählten Tag, Monat oder das Jahr und zusätzlich unabhängig davon die Gesamteinsparung über alle verfügbaren Tageswerte. Monatswerte allein reichen für eine tagesgenaue Berechnung nicht aus.
- Über **Datei → Historie als CSV exportieren** lassen sich die gespeicherten Logger-Werte exportieren. Der vorläufige Zwischenstand ist darin nicht enthalten.
- Beim Schließen wird die Anwendung beendet. Ein laufender Abruf kann dabei abgebrochen werden; bereits gespeicherte Werte bleiben erhalten.

## Lokale Dateien und Sicherheit

- `settings.json`: lokale IP-Adresse und Einstellungen; wird beim Speichern erstellt.
- `data/energy.sqlite3`: eigene lokale Historie der Desktop-Version.
- `.venv`: lokale Python-Umgebung. Sie und die Daten gehören nicht in Git. `pv_dashboard.ico` und `pv_dashboard.png` sind die Symbolgrafiken der Desktop-Verknüpfung.
- Zur Sicherung `settings.json` und den Ordner `data` bei geschlossenem Programm kopieren. Für einen Umzug den Projektordner einschließlich dieser Daten, aber ohne `.venv` und alte Verknüpfung kopieren und am neuen Ort `install.bat` ausführen.
- Falls ein Abruf fehlschlägt, IP-Adresse, Port und Heimnetzverbindung prüfen. Bereits gespeicherte Werte bleiben verfügbar.
- Die lokale Geräteverbindung ist nicht authentifiziert oder verschlüsselt. Port `8899` nicht ins Internet weiterleiten.
- Die Anwendung liest Messwerte aus und nimmt keine Konfigurationsänderungen am Wechselrichter vor. Sie ist unabhängig entwickelt und nicht vom Gerätehersteller unterstützt.

## Prüfung

Für Entwickler können die lokalen Tests im Ordner `PVDashboard` ausgeführt werden:

```powershell
python -m unittest discover -s . -p test_dashboard.py -v
```

Die Tests simulieren die Geräteantworten und verwenden temporäre Datenbanken. Ein Test direkt am eigenen Wechselrichter ist zusätzlich erforderlich.