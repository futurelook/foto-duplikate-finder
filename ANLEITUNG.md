# Foto-Duplikate-Finder

Findet doppelte Fotos und Videos und verschiebt die überflüssigen Kopien in den Papierkorb.

## Starten
**Mit Installer (empfohlen):** **Foto-Duplikate-Finder-Setup.exe** ausführen, danach die App über das Startmenü oder das Desktop-Symbol starten. Administratorrechte sind nicht nötig. Ein Update wird einfach darüber installiert, Einstellungen bleiben erhalten. Entfernen lässt sich die App in den Windows-Einstellungen unter „Installierte Apps“.

**Ohne Installation:** Doppelklick auf **Foto-Duplikate-Finder.exe**. Diese Datei kann einfach kopiert werden (z. B. auf einen USB-Stick). Sie entpackt sich bei jedem Start neu und startet deshalb deutlich langsamer.

Alternativ (mit installiertem Python): Doppelklick auf `Foto-Duplikate-Finder.pyw`.

## Neu bauen (nach Änderungen am Code)
Installer (benötigt zusätzlich [Inno Setup 6](https://jrsoftware.org/isinfo.php), Versionsnummer anpassen):
```
python -m PyInstaller --noconfirm windows/FotoDuplikateFinder.spec
ISCC /DVersion=1.6 windows\installer.iss
```
Einzelne exe:
```
python -m PyInstaller --noconfirm --onefile --windowed --name "Foto-Duplikate-Finder" --icon icon.ico --add-data "icon.ico;." --add-data "LICENSE;." --add-data "lizenzen;lizenzen" foto_duplikate.py --distpath .
```

## So geht's
1. **Ordner auswählen:** „Ordner hinzufügen …“ oder „Mein Bilder-Ordner“. Du kannst mehrere Ordner wählen, auch eine externe Festplatte. Duplikate werden auch über Ordnergrenzen hinweg gefunden.
2. **Optionen:**
   - *Suchen nach*: Kreuze **Fotos**, **Videos** oder beides an.
   - *Auch ähnliche finden*: findet zusätzlich verkleinerte, neu gespeicherte, gedrehte oder in ein anderes Format umgewandelte Kopien.
   - *Ähnlichkeit*: „Streng“ ist sicher. Bei „Normal“ oder „Locker“ werden auch Serienbilder zusammengefasst, die sich kaum unterscheiden. Diese Gruppen bitte selbst prüfen.
   - *Mindestgröße*: kleine Dateien (z. B. Vorschaubilder, Icons) werden ignoriert.
   - *Videos*: Unterstützt werden gängige Formate (MP4, MOV, AVI, MKV, WMV, MTS …). Ähnliche Videos müssen gleich lang sein; gekürzte Fassungen werden nicht erkannt. Die Videoanalyse dauert deutlich länger als bei Fotos.
   - *Nur-online-Dateien überspringen*: Fotos, die nur in OneDrive liegen, werden nicht heruntergeladen.
3. **Suche starten.**
4. **Prüfen:** Links stehen die Gruppen, rechts die Fotos. Ein Klick aufs Bild markiert es zum Löschen (rot). Das beste Exemplar (höchste Auflösung, bei Gleichstand das HEIC-Original, sonst die größte bzw. älteste Datei) ist mit ★ gekennzeichnet.
   - **Identische** Kopien sind nach der Suche schon markiert.
   - **Ähnliche** Fotos sind nicht markiert. Prüfe sie oder nutze „automatisch markieren“.
   - **Filtern:** Über der Liste kannst du nur Fotos oder Videos, nur identische oder ähnliche und nur große Gruppen anzeigen. „Markierte löschen …“ und „Angezeigte Gruppen automatisch markieren“ wirken nur auf die angezeigten Gruppen.
   - **Sortieren:** Klicke auf eine Spaltenüberschrift, ein zweiter Klick dreht die Reihenfolge um.
   - **„Groß vergleichen“** zeigt zwei Dateien nebeneinander: Mausrad = Zoom, Ziehen = Ausschnitt verschieben. Bei Videos wählst du mit dem Schieberegler die Stelle.
5. **„Markierte löschen …“** – erst jetzt wird nach einer Rückfrage etwas gelöscht. Die App warnt, wenn in einer Gruppe alle Dateien markiert sind.
   - **Netzlaufwerke und USB-Sticks haben keinen Windows-Papierkorb.** Für solche Dateien (und für Dateien, die nicht mehr in den Papierkorb passen) fragt die App extra nach, bevor sie **endgültig** löscht. Bei „Nein“ bleiben sie erhalten.
   - Wurde eine Datei seit der Suche geändert oder fehlt inzwischen das Exemplar zum Behalten, wird sie nicht gelöscht.
6. **Papierkorb leeren**, damit der Speicherplatz tatsächlich frei wird.

## Suchgedächtnis und Einstellungen
- Die App merkt sich, welche Dateien sie schon geprüft hat. Eine zweite Suche prüft nur neue und geänderte Dateien, auch nach einem Abbruch. „Suchgedächtnis leeren“ setzt das zurück; Fotos und Videos bleiben unberührt.
- Ordner und Optionen sind beim nächsten Start wieder eingestellt.
- Beides liegt nur auf diesem PC unter `%LOCALAPPDATA%\FotoDuplikateFinder`.

## Hinweise
- Unterstützt: JPG, PNG, GIF, BMP, TIFF, WEBP, AVIF und HEIC (iPhone). RAW (CR2, NEF, ARW, DNG …) wird nur als exakt identische Kopie erkannt.
- Nur für den Start aus dem Quellcode nötig: Python 3 mit Pillow, PyAV und pillow-heif (`pip install -r requirements.txt`).
