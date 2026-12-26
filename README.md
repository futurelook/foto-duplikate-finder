# Foto-Duplikate-Finder

Findet doppelte und ähnliche Fotos und Videos und hilft dir, Speicherplatz freizugeben. Alles läuft auf deinem eigenen Rechner, es wird nichts ins Internet hochgeladen.

![Bildschirmfoto der App](docs/bildschirmfoto.png)

## Herunterladen (Windows)

1. Unter [Releases](../../releases/latest) die Datei **Foto-Duplikate-Finder-Setup.exe** herunterladen und ausführen.
2. Die App über das Startmenü oder das Desktop-Symbol starten.

Administratorrechte sind nicht nötig. Wer nichts installieren möchte, nimmt stattdessen **Foto-Duplikate-Finder.exe**. Sie läuft ohne Installation, startet aber deutlich langsamer.

Beim ersten Start kann Windows SmartScreen warnen, weil die Dateien nicht signiert sind: „Weitere Informationen“ → „Trotzdem ausführen“.

## Mac

Für Macs mit Apple-Chip (M1 oder neuer) ab macOS 14: unter [Releases](../../releases/latest) die Datei **Foto-Duplikate-Finder-Mac.zip** herunterladen, entpacken und die App in den Ordner „Programme“ ziehen.

Installation, erster Start und Besonderheiten stehen in der [Mac-Anleitung](mac/ANLEITUNG-MAC.md).

## Was die App kann

- **Identische Kopien** finden, auch über mehrere Ordner und Laufwerke hinweg
- **Ähnliche Fotos** finden: verkleinert, neu gespeichert, gedreht oder in ein anderes Format umgewandelt
- **Ähnliche Videos** finden, zum Beispiel neu komprimiert oder in einem anderen Format
- **iPhone-Fotos (HEIC)** anzeigen und mit JPG-Kopien vergleichen
- Zwei Dateien **groß nebeneinander** vergleichen, mit Zoom
- Gruppen **filtern und sortieren**
- **Suchgedächtnis:** Eine zweite Suche prüft nur neue und geänderte Dateien, auch nach einem Abbruch

## So geht's

1. Einen oder mehrere Ordner hinzufügen.
2. Auswählen, ob Fotos, Videos oder beides gesucht werden soll, und die Suche starten.
3. Die Gruppen prüfen. Das empfohlene Exemplar ist mit ★ gekennzeichnet. Identische Kopien sind schon zum Löschen markiert, ähnliche nicht.
4. „Markierte löschen …“ anklicken und die Rückfrage bestätigen.

Ausführlich steht alles in der [Anleitung](ANLEITUNG.md).

## Sicherheit beim Löschen

- Ohne deine Bestätigung wird nichts gelöscht.
- Gelöschte Dateien landen im Papierkorb.
- **Netzlaufwerke und USB-Sticks haben unter Windows keinen Papierkorb.** Dort löscht die App erst nach einer eigenen Rückfrage, und dann **endgültig**. Auf dem Mac gilt das für Netzlaufwerke.
- Auf dem Mac werden Mediatheken (zum Beispiel von Apple Fotos) ausgelassen, damit sie nicht beschädigt werden.
- Wurde eine Datei seit der Suche geändert oder fehlt das Exemplar zum Behalten, wird sie nicht gelöscht.

Trotzdem gilt: Lege vor dem großen Aufräumen eine Sicherung deiner Fotos an.

## Grenzen

- Ähnliche Videos müssen fast gleich lang sein. Gekürzte Fassungen werden nicht erkannt.
- RAW-Fotos (CR2, NEF, ARW, DNG …) werden nur als exakt identische Kopien erkannt.
- Bei der Ähnlichkeit „Normal“ und „Locker“ können auch Serienbilder in einer Gruppe landen.

## Aus dem Quellcode starten

Benötigt Python 3:

```
pip install -r requirements.txt
python foto_duplikate.py
```

Wie Installer und exe gebaut werden, steht in der [Anleitung](ANLEITUNG.md).

## Datenschutz

Die App überträgt keine Daten ins Internet. Einstellungen und Suchgedächtnis (Dateipfade, Größen und Prüfwerte) liegen nur auf deinem Gerät und lassen sich dort löschen.

## Lizenz und Haftung

Copyright (C) 2026 futurelook

Freie Software unter der [GNU General Public License, Version 3 oder neuer](LICENSE). Du darfst die App nutzen, weitergeben und verändern. Gibst du sie weiter, muss auch der Quellcode unter dieser Lizenz verfügbar sein.

Die App wird **ohne jede Garantie** bereitgestellt, soweit das Gesetz es erlaubt. Sie löscht Dateien, die du dafür markierst. Lege vorher eine Sicherung an.

Die enthaltenen Bausteine und ihre Lizenzen stehen unter [lizenzen/BAUSTEINE.md](lizenzen/BAUSTEINE.md).
