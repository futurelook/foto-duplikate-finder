# Enthaltene Bausteine

Die fertigen Apps (exe und Mac-App) enthalten freie Software anderer Autoren. Vielen Dank dafür! Die vollständigen Lizenztexte liegen in diesem Ordner, der Text der GPL Version 3 in der Datei `LICENSE`.

| Baustein | Version | Lizenz | Quellcode |
|---|---|---|---|
| Python mit Tcl/Tk und SQLite | 3.13 (Mac), 3.14 (Windows) | PSF, Tcl/Tk-Lizenz, Public Domain | https://www.python.org |
| Pillow | 13.0.0 | MIT-CMU | https://github.com/python-pillow/Pillow |
| PyAV | 19.1.0 | BSD-3-Clause | https://github.com/PyAV-Org/PyAV |
| FFmpeg (in PyAV) | wie PyAV 19.1.0 | LGPL/GPL ab Version 3 | https://ffmpeg.org |
| x264, x265 (in PyAV und pillow-heif) | wie dort | GPL ab Version 2 | https://code.videolan.org/videolan/x264, https://github.com/Multicorewareinc/x265 |
| pillow-heif | 1.9.0 | BSD-3-Clause | https://github.com/bigcat88/pillow_heif |
| libheif, libde265 (in pillow-heif) | 1.23.7, 1.1.3 | LGPL ab Version 3 | https://github.com/strukturag |
| PyObjC (nur Mac) | siehe `requirements.txt` | MIT | https://github.com/ronaldoussoren/pyobjc |
| PyInstaller (Startprogramm) | 6.22.3 | GPL ab Version 2 mit Ausnahme | https://github.com/pyinstaller/pyinstaller |
| Inno Setup (nur im Windows-Installer) | 6 | Inno Setup License | https://jrsoftware.org/isinfo.php |

PyAV bringt weitere freie Bibliotheken mit, zum Beispiel dav1d, libvpx, Opus, SVT-AV1, libwebp, FreeType, HarfBuzz und zlib. Quellen und Bauanleitung dazu: https://github.com/PyAV-Org/pyav-ffmpeg
