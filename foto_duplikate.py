"""
Foto-Duplikate-Finder
Findet identische und ähnliche Fotos und Videos und verschiebt die überflüssigen
Kopien in den Papierkorb (Windows und macOS). Wo es keinen Papierkorb gibt (z. B. Netzlaufwerke),
wird nur nach ausdrücklicher Rückfrage endgültig gelöscht.

Copyright (C) 2026 futurelook
SPDX-License-Identifier: GPL-3.0-or-later
"""

import ctypes
import hashlib
import json
import os
import queue
import sqlite3
import subprocess
import sys
import threading
import time
import traceback
import uuid
from collections import OrderedDict, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from ctypes import wintypes

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageFile, ImageOps, ImageTk

IS_MAC = sys.platform == "darwin"
if IS_MAC:
    import objc
    from Foundation import NSURL, NSFileManager, NSURLVolumeIsLocalKey
else:
    import winreg

ImageFile.LOAD_TRUNCATED_IMAGES = True
Image.MAX_IMAGE_PIXELS = None

try:  # optional: iPhone-Fotos (HEIC) auch visuell vergleichen
    import pillow_heif  # type: ignore

    pillow_heif.register_heif_opener()
    HEIF_OK = True
except Exception:
    HEIF_OK = False

try:  # Videos: Vorschaubilder und Vergleich ähnlicher Videos
    import av

    av.logging.set_level(av.logging.PANIC)
    VIDEO_OK = True
except Exception:
    VIDEO_OK = False

APP_TITLE = "Foto-Duplikate-Finder"
APP_VERSION = "1.5"
APP_DIR = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
ABOUT = f"""{APP_TITLE} {APP_VERSION}
Copyright (C) 2026 futurelook

Diese App ist freie Software. Du darfst sie unter den Bedingungen der GNU General Public License, \
Version 3 oder neuer, weitergeben und verändern.

Die App wird OHNE JEDE GARANTIE bereitgestellt, auch ohne die Gewähr, dass sie für einen bestimmten \
Zweck geeignet ist. Einzelheiten stehen in der Lizenz weiter unten.

Die App löscht Dateien, die du dafür markierst. Lege vorher eine Sicherung deiner Fotos und Videos an \
und prüfe besonders ähnliche Dateien selbst.

Quellcode: https://github.com/futurelook/foto-duplikate-finder

Die App überträgt keine Daten ins Internet. Einstellungen und Suchgedächtnis liegen nur auf diesem \
Gerät: {{data_dir}}
"""
DATA_DIR = os.path.join(os.path.expanduser("~/Library/Application Support") if IS_MAC
                        else os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "FotoDuplikateFinder")
CLOUD_NAME = "iCloud" if IS_MAC else "OneDrive"

DECODABLE_EXT = {".jpg", ".jpeg", ".jpe", ".jfif", ".png", ".gif", ".bmp",
                 ".tif", ".tiff", ".webp", ".avif"}
if HEIF_OK:
    DECODABLE_EXT |= {".heic", ".heif"}
OTHER_EXT = {".heic", ".heif", ".cr2", ".cr3", ".nef", ".arw", ".dng", ".orf",
             ".rw2", ".raf", ".srw", ".pef"}
PHOTO_EXT = DECODABLE_EXT | OTHER_EXT
VIDEO_EXT = {".mp4", ".m4v", ".mov", ".avi", ".mkv", ".wmv", ".mts", ".m2ts", ".mpg",
             ".mpeg", ".3gp", ".3g2", ".webm", ".flv", ".vob", ".asf"}
VIDEO_FRAMES = 8   # so viele über die Laufzeit verteilte Einzelbilder werden verglichen
VIDEO_WORKERS = 3  # Videos sind rechenintensiv -> weniger gleichzeitig

# Ähnlichkeitsstufen -> maximale Hamming-Distanz der 64-Bit-Bildsignatur (<= 7)
LEVELS = OrderedDict([
    ("Sehr streng", 1),
    ("Streng", 3),
    ("Normal", 5),
    ("Locker", 7),
])
DEFAULT_LEVEL = "Streng"

CHUNK = 64 * 1024
CLOUD_ONLY_ATTRS = 0x00400000 | 0x00040000 | 0x00001000  # RECALL_ON_DATA_ACCESS | RECALL_ON_OPEN | OFFLINE

MAC_DATALESS = 0x40000000  # SF_DATALESS: Inhalt liegt nur in iCloud
# Mediatheken und Projekte sehen im Finder wie eine Datei aus; darin zu löschen, würde sie beschädigen
MAC_LIBRARIES = (".photoslibrary", ".photolibrary", ".migratedphotolibrary", ".aplibrary", ".imovielibrary",
                 ".fcpbundle", ".tvlibrary", ".musiclibrary", ".theater", ".lrdata", ".cocatalog", ".app")

# Farben
BG = "#f3f4f6"
CARD_BG = "#ffffff"
CARD_BORDER = "#d1d5db"
MARK_BG = "#fde8e8"
MARK_BORDER = "#dc2626"
THUMB_BG = "#e5e7eb"
MUTED = "#6b7280"
KEEP_FG = "#047857"


# --------------------------------------------------------------------------- Hilfsfunktionen

def human_size(n):
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            if unit == "B":
                return f"{int(n)} B"
            return f"{n:.1f} {unit}".replace(".", ",")
        n /= 1024


def ui_font(size, *style):
    """Schriftgröße in Punkt; auf dem Mac sind Punkte kleiner als unter Windows."""
    return (".AppleSystemUIFont", size + 3, *style) if IS_MAC else ("Segoe UI", size, *style)


def in_mac_library(path):
    return IS_MAC and any(part.lower().endswith(MAC_LIBRARIES) for part in os.path.realpath(path).split(os.sep))


def is_cloud_only(st):
    if IS_MAC:
        return bool(getattr(st, "st_flags", 0) & MAC_DATALESS)
    return bool(getattr(st, "st_file_attributes", 0) & CLOUD_ONLY_ATTRS)


def fmt_int(n):
    return f"{n:,}".replace(",", ".")


def pictures_folder():
    """Echten Bilder-Ordner ermitteln (auch wenn er nach OneDrive umgeleitet ist)."""
    if IS_MAC:
        return os.path.expanduser("~/Pictures")
    try:
        class GUID(ctypes.Structure):
            _fields_ = [("d1", ctypes.c_uint32), ("d2", ctypes.c_uint16),
                        ("d3", ctypes.c_uint16), ("d4", ctypes.c_ubyte * 8)]

        guid = GUID.from_buffer_copy(uuid.UUID("33E28130-4E1E-4676-835A-98395C3BC3BB").bytes_le)
        out = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(out)) == 0:
            path = out.value
            ctypes.windll.ole32.CoTaskMemFree(out)
            if path and os.path.isdir(path):
                return path
    except Exception:
        pass
    return os.path.join(os.path.expanduser("~"), "Pictures")


class SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT),
                ("pFrom", ctypes.c_void_p), ("pTo", ctypes.c_void_p),
                ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
                ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]


def move_to_recycle_bin(path):
    """Datei in den Papierkorb verschieben (wiederherstellbar)."""
    path = os.path.abspath(path)
    if IS_MAC:
        with objc.autorelease_pool():
            done, _where, err = NSFileManager.defaultManager().trashItemAtURL_resultingItemURL_error_(
                NSURL.fileURLWithPath_(path), None, None)
        if not done:  # nie ersatzweise endgültig löschen
            raise OSError(str(err.localizedDescription()) if err else "Papierkorb nicht verfügbar")
        return
    buf = ctypes.create_unicode_buffer(path + "\0")  # doppelt nullterminiert
    op = SHFILEOPSTRUCTW()
    op.wFunc = 3  # FO_DELETE
    op.pFrom = ctypes.cast(buf, ctypes.c_void_p)
    # FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI | FOF_WANTNUKEWARNING
    op.fFlags = 0x40 | 0x10 | 0x04 | 0x400 | 0x4000
    res = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if res != 0 or op.fAnyOperationsAborted:
        raise OSError(f"Windows-Fehlercode {res}")
    if os.path.exists(path):
        raise OSError("Datei ist noch vorhanden")


def _volume_of(path):
    buf = ctypes.create_unicode_buffer(1024)
    if not ctypes.windll.kernel32.GetVolumePathNameW(os.path.abspath(path), buf, 1024):
        return None
    return buf.value


class SHQUERYRBINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("i64Size", ctypes.c_int64), ("i64NumItems", ctypes.c_int64)]


def recycle_bin_free(volume):
    """Freier Platz (Bytes) im Papierkorb eines Laufwerks; 0, wenn es dort keinen gibt.
    Im Zweifel 0 – dann fragt die App nach, statt still endgültig zu löschen."""
    k32 = ctypes.windll.kernel32
    if not volume or k32.GetDriveTypeW(volume) != 3:  # nur fest eingebaute/externe Festplatten
        return 0
    guid = ctypes.create_unicode_buffer(64)
    if not k32.GetVolumeNameForVolumeMountPointW(volume, guid, 64):
        return 0
    key = guid.value[guid.value.find("{"):guid.value.find("}") + 1]
    base = r"Software\Microsoft\Windows\CurrentVersion\Explorer\BitBucket\Volume"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, base + "\\" + key) as k:
            if winreg.QueryValueEx(k, "NukeOnDelete")[0]:
                return 0
            capacity = winreg.QueryValueEx(k, "MaxCapacity")[0] * 1024 * 1024
    except OSError:
        return 0
    info = SHQUERYRBINFO()
    info.cbSize = ctypes.sizeof(info)
    if ctypes.windll.shell32.SHQueryRecycleBinW(volume, ctypes.byref(info)) != 0:
        return 0
    return max(0, capacity - info.i64Size)


def mac_volume_is_local(path):
    """Im Zweifel False – dann fragt die App nach."""
    try:
        with objc.autorelease_pool():
            found, value, _err = NSURL.fileURLWithPath_(path).getResourceValue_forKey_error_(
                None, NSURLVolumeIsLocalKey, None)
            return bool(found and value)
    except Exception:
        return False


def split_by_recycle_bin(files):
    """Teilt in (passt in den Papierkorb, würde endgültig gelöscht). Berücksichtigt auch,
    dass viele Dateien zusammen den Papierkorb überfüllen und Älteres verdrängen würden."""
    if IS_MAC:  # Papierkorb ohne Größengrenze, aber nicht verlässlich auf Netzlaufwerken
        ok, permanent = [], []
        for f in files:
            (ok if mac_volume_is_local(f.path) else permanent).append(f)
        return ok, permanent
    free, ok, permanent = {}, [], []
    for f in sorted(files, key=lambda f: f.size):
        vol = _volume_of(f.path)
        if vol not in free:
            free[vol] = recycle_bin_free(vol)
        if f.size < free[vol]:
            free[vol] -= f.size
            ok.append(f)
        else:
            permanent.append(f)
    return ok, permanent


def open_file(path):
    if IS_MAC:
        subprocess.Popen(["open", path])
        return
    try:
        os.startfile(path)
    except OSError as e:
        messagebox.showerror(APP_TITLE, f"Datei konnte nicht geöffnet werden:\n{e}")


def show_in_explorer(path):
    if IS_MAC:
        subprocess.Popen(["open", "-R", path])
        return
    subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])


def is_video(path):
    return os.path.splitext(path)[1].lower() in VIDEO_EXT


def fmt_duration(sec):
    sec = int(round(sec))
    h, m, s = sec // 3600, sec // 60 % 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def dhash_bits(im):
    """64-Bit-Bildsignatur (Helligkeitsunterschiede benachbarter Felder)."""
    px = im.convert("L").resize((9, 8), Image.Resampling.BOX).tobytes()
    bits = 0
    for row in range(8):
        base = row * 9
        for col in range(8):
            bits = (bits << 1) | (px[base + col] > px[base + col + 1])
    return bits


class VideoReader:
    """Liest einzelne Bilder aus einem Video, richtig gedreht und verkleinert."""

    def __init__(self, path):
        self.c = av.open(path)
        try:
            self.s = self.c.streams.video[0]
            self.s.codec_context.thread_count = 2
            self.s.codec_context.thread_type = "AUTO"
            self.t0 = float((self.s.start_time or 0) * self.s.time_base)
            if self.s.duration:
                self.duration = float(self.s.duration * self.s.time_base)
            else:
                self.duration = (self.c.duration or 0) / av.time_base
            self.size = (self.s.codec_context.width, self.s.codec_context.height)
        except Exception:
            self.c.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.c.close()

    def image_at(self, sec, max_px):
        target = self.t0 + sec
        self.c.seek(int(target / self.s.time_base), stream=self.s, backward=True)
        frame = None
        for n, frame in enumerate(self.c.decode(self.s)):
            # bis zum gewünschten Zeitpunkt vorlaufen: Kopien haben andere Schlüsselbilder
            if frame.time is None or frame.time >= target - 0.02 or n >= 900:
                break
        if frame is None:
            return None
        sar = self.s.sample_aspect_ratio
        w, h = frame.width * (float(sar) if sar else 1.0), frame.height
        k = min(1.0, max_px / max(w, h))
        im = frame.to_image(width=max(2, round(w * k)), height=max(2, round(h * k)),
                            interpolation="AREA")
        rot = getattr(frame, "rotation", 0) or 0
        return im.rotate(rot, expand=True) if rot else im


def load_video_thumbnail(path, size):
    try:
        with VideoReader(path) as v:
            im = v.image_at(v.duration * 0.1, size)
            if im is None:
                return None, None
            w, h = v.size
            if (im.width > im.height) != (w > h):
                w, h = h, w
            return im, (w, h, v.duration)
    except Exception:
        return None, None


def load_thumbnail(path, size):
    if is_video(path):
        return load_video_thumbnail(path, size)
    try:
        with Image.open(path) as im:
            dims = im.size
            try:
                im.draft("RGB", (size, size))
            except Exception:
                pass
            im = ImageOps.exif_transpose(im)
            im.thumbnail((size, size))
            if im.mode not in ("RGB", "RGBA"):
                im = im.convert("RGBA" if im.mode in ("P", "LA", "PA") else "RGB")
            im.load()
            return im, dims
    except Exception:
        return None, None


# --------------------------------------------------------------------------- Datenmodell

class FileInfo:
    __slots__ = ("path", "size", "mtime", "quick", "full", "dhash", "w", "h", "aspect", "idx",
                 "video", "duration", "vhash", "vframes", "mtime_ns", "dirty")

    def __init__(self, path, size, mtime, idx, mtime_ns=0):
        self.path = path
        self.size = size
        self.mtime = mtime
        self.quick = None
        self.full = None
        self.dhash = None
        self.w = None
        self.h = None
        self.aspect = None
        self.idx = idx
        self.video = is_video(path)
        self.mtime_ns = mtime_ns
        self.dirty = False   # neue Ergebnisse, die noch nicht im Suchgedächtnis stehen
        self.duration = None
        self.vhash = None    # Signaturen aller Einzelbilder hintereinander (je 64 Bit)
        self.vframes = 0     # davon aussagekräftig (nicht einfarbig)

    @property
    def pixels(self):
        return (self.w or 0) * (self.h or 0)

    def keep_key(self):
        # höchste Auflösung, dann HEIC-Original vor daraus umgewandelten Bildern,
        # dann größte Datei, dann ältestes Datum, dann kürzester Pfad
        converted = not self.path.lower().endswith((".heic", ".heif"))
        return (-self.pixels, converted, -self.size, self.mtime, len(self.path))


# --------------------------------------------------------------------------- Gedächtnis

def load_settings():
    try:
        with open(os.path.join(DATA_DIR, "einstellungen.json"), encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(data):
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        target = os.path.join(DATA_DIR, "einstellungen.json")
        with open(target + ".neu", "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.replace(target + ".neu", target)
    except OSError:
        pass


def cache_file():
    return os.path.join(DATA_DIR, "suchgedaechtnis.db")


def about_text():
    """Hinweise, Bausteinliste und alle Lizenztexte."""
    parts = [ABOUT.format(data_dir=DATA_DIR)]
    folder = os.path.join(APP_DIR, "lizenzen")
    try:
        names = [os.path.join(folder, "BAUSTEINE.md"), os.path.join(APP_DIR, "LICENSE")]
        names += [os.path.join(folder, n) for n in sorted(os.listdir(folder)) if n.endswith(".txt")]
        for path in names:
            with open(path, encoding="utf-8", errors="replace") as fh:
                parts.append(f"{'=' * 60}\n{os.path.basename(path)}\n{'=' * 60}\n\n{fh.read()}")
    except OSError:
        parts.append("Lizenztexte: https://www.gnu.org/licenses/gpl-3.0.html")
    return "\n\n".join(parts)


class HashCache:
    """Merkt sich Prüfsummen und Bildsignaturen. Ein Eintrag gilt nur, solange Größe und
    Änderungszeit der Datei unverändert sind. Fehler hier dürfen die Suche nie stören."""
    VERSION = 1
    FIELDS = ("quick", "full", "dhash", "w", "h", "aspect", "duration", "vhash", "vframes")

    def __init__(self, path):
        self.db = None
        for _ in range(2):
            try:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                self.db = sqlite3.connect(path, timeout=10)
                if self.db.execute("PRAGMA user_version").fetchone()[0] != self.VERSION:
                    self.db.execute("DROP TABLE IF EXISTS files")
                    self.db.execute(f"PRAGMA user_version = {self.VERSION}")
                self.db.execute("CREATE TABLE IF NOT EXISTS files (path TEXT PRIMARY KEY, size INTEGER, "
                                "mtime INTEGER, quick TEXT, full TEXT, dhash TEXT, w INTEGER, h INTEGER, "
                                "aspect REAL, duration REAL, vhash TEXT, vframes INTEGER)")
                self.db.commit()
                return
            except sqlite3.OperationalError:
                self.close()  # z. B. gerade gesperrt -> ohne Gedächtnis weitersuchen
                return
            except sqlite3.DatabaseError:
                self.close()  # beschädigt -> neu anlegen
                try:
                    os.remove(path)
                except OSError:
                    return
            except OSError:
                return

    @staticmethod
    def key(path):
        return os.path.normcase(os.path.abspath(path))

    def load(self, files):
        """Trägt bekannte Werte ein; liefert die Zahl der wiedererkannten Dateien."""
        if not self.db:
            return 0
        hits = 0
        try:
            by_key = {self.key(f.path): f for f in files}
            for path, size, mtime, *vals in self.db.execute(
                    f"SELECT path, size, mtime, {', '.join(self.FIELDS)} FROM files"):
                f = by_key.get(path)
                if f is None or f.size != size or f.mtime_ns != mtime:
                    continue
                for name, val in zip(self.FIELDS, vals):
                    if name in ("dhash", "vhash") and val is not None:
                        val = int(val, 16)
                    setattr(f, name, val)
                f.vframes = f.vframes or 0
                hits += 1
        except (sqlite3.Error, ValueError):
            pass
        return hits

    def save(self, files):
        if not self.db:
            return
        rows = []
        for f in files:
            if f.dirty:
                f.dirty = False
                rows.append((self.key(f.path), f.size, f.mtime_ns, f.quick, f.full,
                             None if f.dhash is None else f"{f.dhash:x}", f.w, f.h, f.aspect, f.duration,
                             None if f.vhash is None else f"{f.vhash:x}", f.vframes))
        if rows:
            try:
                with self.db:
                    self.db.executemany(f"INSERT OR REPLACE INTO files VALUES ({','.join('?' * 12)})", rows)
            except sqlite3.Error:
                pass

    def forget(self, paths):
        if self.db:
            try:
                with self.db:
                    self.db.executemany("DELETE FROM files WHERE path = ?", [(self.key(p),) for p in paths])
            except sqlite3.Error:
                pass

    def close(self):
        if self.db:
            self.db.close()
            self.db = None


# --------------------------------------------------------------------------- Suche

class Scanner(threading.Thread):
    def __init__(self, folders, out_q, similar=True, threshold=3, min_bytes=0, skip_cloud=True,
                 photos=True, videos=True, cache_path=None):
        super().__init__(daemon=True)
        self.folders = folders
        self.q = out_q
        self.similar = similar
        self.threshold = max(0, min(7, threshold))
        self.min_bytes = min_bytes
        self.skip_cloud = skip_cloud
        self.cache_path = cache_path
        self.cache = None
        self.extensions = (PHOTO_EXT if photos else set()) | (VIDEO_EXT if videos else set())
        self.cancel = threading.Event()
        self.workers = max(2, min(8, (os.cpu_count() or 4)))
        self.stats = {"files": 0, "cached": 0, "libraries": 0, "denied": 0, "videos": 0, "cloud_skipped": 0, "unreadable": 0}

    # -- Kommunikation
    def _status(self, text):
        self.q.put(("status", text))

    def run(self):
        start = time.monotonic()
        try:
            groups = self._run()
            self.stats["seconds"] = time.monotonic() - start
            self.stats["cancelled"] = self.cancel.is_set()
            self.q.put(("done", groups, self.stats))
        except Exception:
            self.q.put(("error", traceback.format_exc()))
        finally:
            if self.cache:
                self.cache.close()

    # -- Ablauf
    def _run(self):
        self.stats["stage"] = "collect"
        files = self._collect()
        self.stats["files"] = len(files)
        self.stats["videos"] = sum(f.video for f in files)
        if self.cancel.is_set() or len(files) < 2:
            return []  # bei Abbruch während der Dateisuche wurde noch nichts verglichen

        if self.cache_path:
            self._status("Lade Suchgedächtnis …")
            self.cache = HashCache(self.cache_path)
            self.stats["cached"] = self.cache.load(files)

        # 1) identische Dateien: je Größen-Gruppe Schnelltest + volle Prüfsumme,
        #    größte Dateien zuerst -> ein Abbruch liefert vollständige Teilergebnisse
        self.stats["stage"] = "exact"
        by_size = defaultdict(list)
        for f in files:
            by_size[f.size].append(f)
        buckets = sorted((lst for lst in by_size.values() if len(lst) > 1),
                         key=lambda lst: lst[0].size, reverse=True)
        cands = [f for lst in buckets for f in lst]
        self._parallel(buckets, self._hash_bucket, "Vergleiche Dateien", weight=len)

        parent = list(range(len(files)))

        def find(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        def union(a, b):
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra

        by_full = defaultdict(list)
        for f in cands:
            if f.full is not None:
                by_full[(f.size, f.full)].append(f)
        for lst in by_full.values():
            for other in lst[1:]:
                union(lst[0].idx, other.idx)

        # 2) ähnliche Bilder über eine Bildsignatur (dHash)
        if self.similar:
            decodable = [f for f in files if os.path.splitext(f.path)[1].lower() in DECODABLE_EXT]
            videos = [f for f in files if f.video] if VIDEO_OK else []
            if not self.cancel.is_set():
                self.stats["stage"] = "similar"
                self._parallel([f for f in decodable if f.dhash is None], self._image_hash, "Bildanalyse")
                self._parallel([f for f in videos if f.vhash is None], self._video_hash, "Videoanalyse",
                               workers=VIDEO_WORKERS)
            self._status("Werte bisherige Ergebnisse aus …" if self.cancel.is_set()
                         else "Vergleiche Bilder und Videos miteinander …")
            self.q.put(("indeterminate",))
            full_mask = (1 << 64) - 1
            hashed = [f for f in decodable if f.dhash is not None and f.dhash not in (0, full_mask)]
            # Ein Abbruch *während* dieses Vergleichs beendet ihn sofort; die bis dahin
            # gefundenen Paare bleiben erhalten.
            already_cancelled = self.cancel.is_set()

            def stop_now():
                return not already_cancelled and self.cancel.is_set()

            # Schubfachprinzip: bei Distanz <= 7 stimmt mind. eines der 8 Bytes exakt überein
            for k in range(8):
                if stop_now():
                    break
                buckets = defaultdict(list)
                shift = 8 * k
                for f in hashed:
                    buckets[(f.dhash >> shift) & 0xFF].append(f)
                for lst in buckets.values():
                    if stop_now():
                        break
                    n = len(lst)
                    if n < 2:
                        continue
                    for i in range(n):
                        a = lst[i]
                        for j in range(i + 1, n):
                            b = lst[j]
                            if (a.dhash ^ b.dhash).bit_count() > self.threshold:
                                continue
                            if abs(a.aspect - b.aspect) > 0.04 * max(a.aspect, b.aspect):
                                continue
                            union(a.idx, b.idx)

            # Videos: gleiche Laufzeit und im Schnitt über alle Einzelbilder ähnlich
            vids = sorted((f for f in videos if f.vhash is not None and f.vframes >= 3),
                          key=lambda f: f.duration)
            for i, a in enumerate(vids):
                if stop_now():
                    break
                tolerance = max(0.3, min(1.5, a.duration * 0.005))
                for j in range(i + 1, len(vids)):
                    b = vids[j]
                    if b.duration - a.duration > tolerance:
                        break
                    if self._videos_alike(a, b):
                        union(a.idx, b.idx)

        # 3) Gruppen bilden
        members = defaultdict(list)
        for f in files:
            members[find(f.idx)].append(f)
        groups = []
        for lst in members.values():
            if len(lst) < 2:
                continue
            fulls = {f.full for f in lst}
            identical = len(fulls) == 1 and None not in fulls
            lst.sort(key=FileInfo.keep_key)
            groups.append(make_group(lst, identical))
        groups.sort(key=lambda g: g["saving"], reverse=True)
        return groups

    def _videos_alike(self, a, b):
        if abs(a.aspect - b.aspect) > 0.04 * max(a.aspect, b.aspect):
            return False
        diff = a.vhash ^ b.vhash
        # etwas toleranter als bei Fotos: Neukomprimieren verschiebt Einzelbilder minimal
        if diff.bit_count() > (self.threshold + 1) * min(a.vframes, b.vframes):
            return False
        mask = (1 << 64) - 1
        return all(((diff >> (64 * k)) & mask).bit_count() <= 16 for k in range(VIDEO_FRAMES))

    def _collect(self):
        self._status("Suche Dateien …")
        self.q.put(("indeterminate",))
        seen = set()
        out = []
        last = 0.0
        same_file = set()

        def denied(_error):
            self.stats["denied"] += 1

        for root in self.folders:
            if in_mac_library(root):
                self.stats["libraries"] += 1
                continue
            for dirpath, dirnames, filenames in os.walk(root, onerror=denied):
                if self.cancel.is_set():
                    return out
                dirnames[:] = [d for d in dirnames
                               if not d.startswith(("$", "."))
                               and d.lower() != "system volume information"]
                if IS_MAC:
                    keep = [d for d in dirnames if not d.lower().endswith(MAC_LIBRARIES)]
                    self.stats["libraries"] += len(dirnames) - len(keep)
                    dirnames[:] = keep
                for name in filenames:
                    if IS_MAC and name.startswith("._"):  # Begleitdateien auf fremden Laufwerken
                        continue
                    ext = os.path.splitext(name)[1].lower()
                    if ext not in self.extensions:
                        continue
                    path = os.path.join(dirpath, name)
                    key = os.path.normcase(os.path.abspath(path))
                    if key in seen:
                        continue
                    seen.add(key)
                    try:
                        st = os.stat(path)
                    except OSError:
                        self.stats["unreadable"] += 1
                        continue
                    if IS_MAC:
                        # Verweise und zweite Pfade auf dieselbe Datei sind keine Kopien
                        ident = (st.st_dev, st.st_ino, st.st_size)
                        if os.path.islink(path) or ident in same_file:
                            continue
                        same_file.add(ident)
                    if self.skip_cloud and is_cloud_only(st):
                        self.stats["cloud_skipped"] += 1
                        continue
                    if st.st_size < max(1, self.min_bytes):
                        continue
                    out.append(FileInfo(path, st.st_size, st.st_mtime, len(out), st.st_mtime_ns))
                now = time.monotonic()
                if now - last > 0.2:
                    last = now
                    self._status(f"Suche Dateien … {fmt_int(len(out))} gefunden")
        return out

    def _parallel(self, items, fn, label, weight=None, workers=None):
        if not items or self.cancel.is_set():
            return
        weight = weight or (lambda _it: 1)
        total = sum(weight(it) for it in items)
        done = 0
        last = 0.0
        self.q.put(("progress", label, 0, total))
        with ThreadPoolExecutor(workers or self.workers) as ex:
            futures = {ex.submit(fn, it): it for it in items}
            finished, saved = [], time.monotonic()
            for fut in as_completed(futures):
                done += weight(futures[fut])
                finished.append(futures[fut])
                if time.monotonic() - saved > 10:  # regelmäßig sichern, falls etwas dazwischenkommt
                    self._remember(finished)
                    finished, saved = [], time.monotonic()
                if self.cancel.is_set():
                    for fut in futures:
                        fut.cancel()
                    break
                now = time.monotonic()
                if now - last > 0.1 or done == total:
                    last = now
                    self.q.put(("progress", label, done, total))
        self._remember(items)

    def _remember(self, items):
        if self.cache:
            self.cache.save([f for it in items for f in (it if isinstance(it, list) else (it,))])

    # -- Arbeitsfunktionen (laufen parallel)
    def _hash_bucket(self, bucket):
        """Alle Dateien gleicher Größe: Schnelltest, bei Treffern volle Prüfsumme.
        Eine bereits begonnene Gruppe wird auch bei Abbruch fertig geprüft (dauert nur kurz),
        damit ihr Ergebnis im Zwischenstand enthalten ist."""
        if self.cancel.is_set():
            return
        for f in bucket:
            if f.quick is None:
                self._quick_hash(f)
        by_quick = defaultdict(list)
        for f in bucket:
            if f.quick is not None:
                by_quick[f.quick].append(f)
        for lst in by_quick.values():
            if len(lst) < 2:
                continue
            for f in lst:
                if f.full is None:
                    self._full_hash(f)

    def _quick_hash(self, f):
        try:
            with open(f.path, "rb") as fh:
                if f.size <= 2 * CHUNK:
                    digest = hashlib.blake2b(fh.read(), digest_size=20).hexdigest()
                    f.quick = f.full = digest
                    f.dirty = True
                    return
                h = hashlib.blake2b(digest_size=16)
                h.update(fh.read(CHUNK))
                fh.seek(-CHUNK, os.SEEK_END)
                h.update(fh.read(CHUNK))
                f.quick = h.hexdigest()
                f.dirty = True
        except OSError:
            self.stats["unreadable"] += 1

    def _full_hash(self, f):
        try:
            h = hashlib.blake2b(digest_size=20)
            read = 0
            with open(f.path, "rb") as fh:
                while True:
                    # nur sehr große Dateien (z. B. Videos) bei Abbruch nicht zu Ende lesen
                    if read > 64 * 1024 * 1024 and self.cancel.is_set():
                        return
                    read += 1024 * 1024
                    block = fh.read(1024 * 1024)
                    if not block:
                        break
                    h.update(block)
            f.full = h.hexdigest()
            f.dirty = True
        except OSError:
            self.stats["unreadable"] += 1

    def _image_hash(self, f):
        if self.cancel.is_set():
            return
        try:
            with Image.open(f.path) as im:
                f.w, f.h = im.size
                try:
                    im.draft("L", (128, 128))
                except Exception:
                    pass
                im = ImageOps.exif_transpose(im)
                f.aspect = im.width / max(1, im.height)
                f.dhash = dhash_bits(im)
                f.dirty = True
        except Exception:
            pass

    def _video_hash(self, f):
        try:
            with VideoReader(f.path) as v:
                if v.duration <= 0:
                    return
                total, useful = 0, 0
                for k in range(VIDEO_FRAMES):
                    if self.cancel.is_set():
                        return
                    im = v.image_at(v.duration * (k + 0.5) / VIDEO_FRAMES, 288)
                    if im is None:
                        return
                    lo, hi = im.convert("L").getextrema()
                    bits = dhash_bits(im) if hi - lo > 12 else 0  # einfarbig = ohne Aussage
                    useful += bits != 0
                    total |= bits << (64 * k)
                f.w, f.h = v.size
                if (im.width > im.height) != (f.w > f.h):
                    f.w, f.h = f.h, f.w  # hochkant gefilmt
                f.aspect = im.width / max(1, im.height)
                f.duration, f.vframes, f.vhash = v.duration, useful, total
                f.dirty = True
        except Exception:
            pass


def check_before_delete(f, keepers):
    """Bricht ab, wenn sich seit der Suche etwas geändert hat, das das Löschen unsicher macht."""
    st = os.stat(f.path)
    if st.st_size != f.size or st.st_mtime_ns != f.mtime_ns:
        raise OSError("wurde seit der Suche geändert – bitte neu suchen")
    for k in keepers:
        try:
            if os.stat(k.path).st_size == k.size:
                return
        except OSError:
            pass
    if keepers:
        raise OSError("das Exemplar zum Behalten ist nicht mehr da – bitte neu suchen")


def make_group(files, identical):
    total = sum(f.size for f in files)
    return {"files": files, "identical": identical, "saving": total - files[0].size}


# --------------------------------------------------------------------------- Großer Vergleich

def load_full_image(path, video_pos=0.1):
    """Bild (oder Einzelbild eines Videos) in voller Größe; None, wenn nicht lesbar."""
    try:
        if is_video(path):
            with VideoReader(path) as v:
                return v.image_at(v.duration * min(video_pos, 0.98), 1920)
        with Image.open(path) as im:
            im = ImageOps.exif_transpose(im)
            if im.width * im.height > 80_000_000:
                im.thumbnail((9000, 9000))
            return im.convert("RGB")
    except Exception:
        return None


def wheel_zoom(delta):
    if IS_MAC and abs(delta) < 120:  # Trackpad: viele kleine Schritte
        return 1.05 ** max(-4, min(4, delta))
    return 1.25 if delta > 0 else 0.8


class CompareWindow(tk.Toplevel):
    """Zwei Bilder nebeneinander; Zoom und Ausschnitt laufen auf beiden Seiten gleich."""

    def __init__(self, app, files):
        super().__init__(app)
        self.app, self.files = app, files
        self.title("Großer Vergleich")
        self.configure(bg=BG)
        self.geometry(f"{int(self.winfo_screenwidth() * 0.85)}x{int(self.winfo_screenheight() * 0.8)}+40+30")
        self.zoom, self.cx, self.cy = 1.0, 0.5, 0.5
        self.drag = None
        self.req = [0, 0]
        self.pos = tk.DoubleVar(value=10)

        bar = ttk.Frame(self, padding=(10, 8, 10, 0))
        bar.pack(fill="x")
        ttk.Button(bar, text="Einpassen", command=self.fit).pack(side="left")
        ttk.Button(bar, text="Originalgröße", command=self.full_size).pack(side="left", padx=6)
        self.lbl_zoom = ttk.Label(bar, text="", foreground=MUTED)
        self.lbl_zoom.pack(side="left", padx=6)
        ttk.Button(bar, text="Schließen", command=self.destroy).pack(side="right")
        if files[0].video:
            ttk.Label(bar, text="Stelle im Video:").pack(side="left", padx=(20, 4))
            sc = ttk.Scale(bar, from_=0, to=98, variable=self.pos, length=260)
            sc.pack(side="left")
            sc.bind("<ButtonRelease-1>", lambda e: [self.load(0), self.load(1)])
        ttk.Label(self, text="Mausrad = Zoom  ·  Ziehen = Ausschnitt verschieben  ·  "
                             "beide Seiten bewegen sich gemeinsam", foreground=MUTED,
                  padding=(10, 4)).pack(fill="x")

        body = tk.Frame(self, bg=BG)
        body.pack(fill="both", expand=True, padx=6, pady=(0, 8))
        body.rowconfigure(0, weight=1)
        names = [f"{i + 1}: {'★ ' if i == 0 else ''}{os.path.basename(f.path)}" for i, f in enumerate(files)]
        self.sides = []
        for k in range(2):
            body.columnconfigure(k, weight=1, uniform="seite")
            frame = tk.Frame(body, bg=CARD_BG, highlightthickness=3, highlightbackground=CARD_BORDER)
            frame.grid(row=0, column=k, sticky="nsew", padx=4)
            sel = ttk.Combobox(frame, values=names, state="readonly")
            sel.current(k)
            sel.pack(fill="x", padx=8, pady=8)
            var = tk.BooleanVar()
            foot = tk.Frame(frame, bg=CARD_BG)
            foot.pack(side="bottom", fill="x", padx=8, pady=6)
            info = tk.Label(foot, bg=CARD_BG, anchor="w", justify="left", font=ui_font(9))
            info.pack(fill="x")
            info.bind("<Configure>", lambda e: e.widget.configure(wraplength=max(100, e.width - 8)))
            tk.Checkbutton(foot, text="Löschen", variable=var, bg=CARD_BG, activebackground=CARD_BG,
                           font=ui_font(10, "bold"), anchor="w",
                           command=lambda k=k: self.toggle(k)).pack(fill="x")
            cv = tk.Canvas(frame, bg=THUMB_BG, highlightthickness=0, cursor="fleur")
            cv.pack(fill="both", expand=True, padx=8)
            side = {"frame": frame, "cv": cv, "var": var, "info": info, "sel": sel, "file": files[k],
                    "img": None, "photo": None, "text": ""}
            self.sides.append(side)
            sel.bind("<<ComboboxSelected>>", lambda e, k=k: self.choose(k))
            cv.bind("<Configure>", lambda e, k=k: self.draw(k))
            cv.bind("<MouseWheel>", lambda e, k=k: self.on_wheel(e, k))
            cv.bind("<ButtonPress-1>", lambda e: setattr(self, "drag", (e.x, e.y)))
            cv.bind("<B1-Motion>", lambda e, k=k: self.on_drag(e, k))
        self.bind("<Escape>", lambda e: self.destroy())
        self.sync_marks()
        self.load(0)
        self.load(1)
        self.focus_set()

    # -- Laden
    def choose(self, k):
        self.sides[k]["file"] = self.files[self.sides[k]["sel"].current()]
        self.sync_marks()
        self.load(k)

    def load(self, k):
        self.req[k] += 1
        req, path, pos = self.req[k], self.sides[k]["file"].path, self.pos.get() / 100
        self.sides[k].update(img=None, text="Lade …")
        self.draw(k)
        threading.Thread(target=lambda: self.app.q.put(
            ("compare", self, k, req, load_full_image(path, pos))), daemon=True).start()

    def loaded(self, k, req, img):
        if req != self.req[k]:
            return
        self.sides[k].update(img=img, text="" if img else "Keine Vorschau verfügbar")
        self.draw(k)

    # -- Zoom und Ausschnitt (cx/cy = Mitte des Ausschnitts, 0..1)
    def scale(self, k):
        side = self.sides[k]
        cw, ch = max(1, side["cv"].winfo_width()), max(1, side["cv"].winfo_height())
        return min(cw / side["img"].width, ch / side["img"].height) * self.zoom

    def draw(self, k):
        side = self.sides[k]
        cv, img = side["cv"], side["img"]
        cv.delete("all")
        cw, ch = cv.winfo_width(), cv.winfo_height()
        if img is None:
            cv.create_text(cw // 2, ch // 2, text=side["text"], fill=MUTED, font=ui_font(11))
            return
        if cw < 10 or ch < 10:
            return
        sc = self.scale(k)
        vw, vh = min(img.width, cw / sc), min(img.height, ch / sc)
        x = min(max(self.cx * img.width - vw / 2, 0), img.width - vw)
        y = min(max(self.cy * img.height - vh / 2, 0), img.height - vh)
        size = (max(1, round(vw * sc)), max(1, round(vh * sc)))
        part = img.resize(size, Image.Resampling.BILINEAR, box=(x, y, x + vw, y + vh))
        side["photo"] = ImageTk.PhotoImage(part, master=self)
        cv.create_image(cw // 2, ch // 2, image=side["photo"])
        if k == 0:
            self.lbl_zoom.configure(text=f"Zoom {self.zoom:.1f}×".replace(".", ","))

    def redraw(self):
        self.draw(0)
        self.draw(1)

    def fit(self):
        self.zoom, self.cx, self.cy = 1.0, 0.5, 0.5
        self.redraw()

    def full_size(self):
        """Das größere der beiden Bilder 1:1; das andere zeigt denselben Ausschnitt."""
        ks = [k for k in (0, 1) if self.sides[k]["img"]]
        if ks:
            k = max(ks, key=lambda k: self.sides[k]["img"].width)
            self.zoom = max(1.0, min(40.0, self.zoom / self.scale(k)))
            self.redraw()

    def on_wheel(self, e, k):
        img = self.sides[k]["img"]
        if img is None:
            return
        old = self.scale(k)
        self.zoom = max(1.0, min(40.0, self.zoom * wheel_zoom(e.delta)))
        new = self.scale(k)
        dx, dy = e.x - self.sides[k]["cv"].winfo_width() / 2, e.y - self.sides[k]["cv"].winfo_height() / 2
        self.cx += dx * (1 / old - 1 / new) / img.width  # Punkt unter dem Mauszeiger bleibt stehen
        self.cy += dy * (1 / old - 1 / new) / img.height
        self.clamp(k)
        self.redraw()

    def on_drag(self, e, k):
        img = self.sides[k]["img"]
        if img is None or self.drag is None:
            return
        sc = self.scale(k)
        self.cx -= (e.x - self.drag[0]) / sc / img.width
        self.cy -= (e.y - self.drag[1]) / sc / img.height
        self.drag = (e.x, e.y)
        self.clamp(k)
        self.redraw()

    def clamp(self, k):
        side, sc = self.sides[k], self.scale(k)
        hw = min(0.5, side["cv"].winfo_width() / sc / side["img"].width / 2)
        hh = min(0.5, side["cv"].winfo_height() / sc / side["img"].height / 2)
        self.cx, self.cy = min(max(self.cx, hw), 1 - hw), min(max(self.cy, hh), 1 - hh)

    # -- Markieren
    def toggle(self, k):
        path = self.sides[k]["file"].path
        self.app._set_mark(path, self.sides[k]["var"].get())
        self.app._sync_visible_marks()

    def sync_marks(self):
        for side in self.sides:
            f = side["file"]
            marked = f.path in self.app.marked
            side["var"].set(marked)
            side["frame"].configure(highlightbackground=MARK_BORDER if marked else CARD_BORDER)
            side["info"].configure(text=f"{self.app._info_text(f)}\n{os.path.dirname(f.path)}")


# --------------------------------------------------------------------------- Oberfläche

FILTER_TYPE = ("Fotos + Videos", "Nur Fotos", "Nur Videos")
FILTER_KIND = ("Alle Arten", "Nur identische", "Nur ähnliche")
FILTER_SIZE = OrderedDict([("Jede Größe", 0), ("ab 1 MB", 1), ("ab 10 MB", 10), ("ab 100 MB", 100),
                           ("ab 1 GB", 1024)])

class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("1320x860")
        if IS_MAC:  # MacBooks: Platz für Menüleiste und Dock lassen
            w = min(1320, self.winfo_screenwidth() - 20)
            self.geometry(f"{w}x{min(860, self.winfo_screenheight() - 140)}+10+30")
        self.minsize(960, 620)
        self.configure(bg=BG)
        try:
            self.iconbitmap(default=os.path.join(APP_DIR, "icon.ico"))
        except Exception:
            pass

        self.q = queue.Queue()
        self.scanner = None
        self.groups = []
        self.by_path = {}
        self.marked = set()
        self.current_group = None
        self.cards = {}
        self.thumb_cache = OrderedDict()
        self.thumb_req = 0
        self.busy = False
        self.visible = []             # angezeigte Gruppen (Index in self.groups), sortiert
        self.sort = ("saving", True)  # Spalte, absteigend
        self.compare = None

        scale = 1.0 if IS_MAC else self.winfo_fpixels("1i") / 96.0
        self.thumb_px = int(210 * scale)

        self._setup_style()
        self._build_ui()
        self._apply_settings(load_settings())
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        if IS_MAC:
            self.createcommand("tk::mac::Quit", self._on_close)  # Cmd+Q
        self.after(80, self._poll)

    # ------------------------------------------------------------ Aufbau
    def _setup_style(self):
        style = ttk.Style(self)
        if "vista" in style.theme_names():
            style.theme_use("vista")
        style.configure("Big.TButton", font=ui_font(11, "bold"), padding=(14, 8))
        style.configure("Danger.TButton", font=ui_font(10, "bold"), padding=(12, 6))
        style.configure("Treeview", rowheight=24 if IS_MAC else int(24 * self.winfo_fpixels("1i") / 96.0))
        style.configure("Title.TLabel", font=ui_font(11, "bold"))
        style.configure("Summary.TLabel", font=ui_font(10, "bold"))

    def _build_ui(self):
        top = ttk.Frame(self, padding=(10, 10, 10, 4))
        top.pack(fill="x")

        lf = ttk.LabelFrame(top, text=" 1. Ordner auswählen ", padding=8)
        lf.pack(side="left", fill="both", expand=True)
        self.folder_list = tk.Listbox(lf, height=4, selectmode="extended", activestyle="none",
                                      font=ui_font(9))
        self.folder_list.pack(side="left", fill="both", expand=True)
        bf = ttk.Frame(lf)
        bf.pack(side="left", fill="y", padx=(8, 0))
        ttk.Button(bf, text="Ordner hinzufügen …", command=self.add_folder).pack(fill="x")
        ttk.Button(bf, text="Mein Bilder-Ordner", command=self.add_pictures).pack(fill="x", pady=4)
        ttk.Button(bf, text="Entfernen", command=self.remove_folder).pack(fill="x")

        of = ttk.LabelFrame(top, text=" 2. Optionen ", padding=8)
        of.pack(side="left", fill="y", padx=10)
        what = ttk.Frame(of)
        what.grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 4))
        ttk.Label(what, text="Suchen nach:").pack(side="left")
        self.var_photos = tk.BooleanVar(value=True)
        ttk.Checkbutton(what, text="Fotos", variable=self.var_photos).pack(side="left", padx=(8, 0))
        self.var_videos = tk.BooleanVar(value=True)
        ttk.Checkbutton(what, text="Videos", variable=self.var_videos).pack(side="left", padx=(8, 0))
        self.var_similar = tk.BooleanVar(value=True)
        ttk.Checkbutton(of, text="Auch ähnliche finden (verkleinert,\nneu gespeichert, gedreht …)",
                        variable=self.var_similar, command=self._sync_options).grid(
            row=1, column=0, columnspan=2, sticky="w")
        ttk.Label(of, text="Ähnlichkeit:").grid(row=2, column=0, sticky="w", pady=(6, 0))
        self.var_level = tk.StringVar(value=DEFAULT_LEVEL)
        self.cb_level = ttk.Combobox(of, textvariable=self.var_level, values=list(LEVELS),
                                     state="readonly", width=13)
        self.cb_level.grid(row=2, column=1, sticky="w", pady=(6, 0))
        ttk.Label(of, text="Mindestgröße (KB):").grid(row=3, column=0, sticky="w", pady=(4, 0))
        self.var_minkb = tk.IntVar(value=20)
        ttk.Spinbox(of, from_=0, to=100000, increment=10, textvariable=self.var_minkb,
                    width=8).grid(row=3, column=1, sticky="w", pady=(4, 0))
        self.var_skipcloud = tk.BooleanVar(value=True)
        ttk.Checkbutton(of, text=f"Nur-online-Dateien ({CLOUD_NAME}) überspringen",
                        variable=self.var_skipcloud).grid(row=4, column=0, columnspan=2,
                                                          sticky="w", pady=(4, 0))

        sf = ttk.LabelFrame(top, text=" 3. Suchen ", padding=8)
        sf.pack(side="left", fill="y")
        self.btn_scan = ttk.Button(sf, text="▶  Suche starten", style="Big.TButton",
                                   command=self.start_scan)
        self.btn_scan.pack(fill="x")
        self.btn_cancel = ttk.Button(sf, text="Abbrechen", command=self.cancel_scan, state="disabled")
        self.btn_cancel.pack(fill="x", pady=(6, 0))
        self.btn_forget = ttk.Button(sf, text="Suchgedächtnis leeren", command=self.clear_cache)
        self.btn_forget.pack(fill="x", side="bottom")
        ttk.Button(sf, text="Über die App", command=self.show_about).pack(fill="x", side="bottom", pady=(0, 4))

        pf = ttk.Frame(self, padding=(10, 2, 10, 0))
        pf.pack(fill="x")
        self.progress = ttk.Progressbar(pf, mode="determinate")
        self.progress.pack(fill="x")
        self.lbl_status = ttk.Label(pf, text="Bereit. Wähle einen oder mehrere Ordner und starte die Suche.")
        self.lbl_status.pack(fill="x", pady=(3, 0))

        # Unterer Bereich (zuerst packen, damit er nie verdrängt wird)
        bot = ttk.Frame(self, padding=(10, 0, 10, 10))
        bot.pack(side="bottom", fill="x")
        self.lbl_marked = ttk.Label(bot, text="Nichts markiert.", style="Summary.TLabel")
        self.lbl_marked.pack(side="left")
        self.btn_delete = ttk.Button(bot, text="🗑  Markierte löschen …", style="Danger.TButton",
                                     command=self.delete_marked)
        self.btn_delete.pack(side="right")
        ttk.Button(bot, text="Alle Markierungen entfernen", command=self.clear_marks).pack(side="right", padx=6)
        ttk.Button(bot, text="Angezeigte Gruppen automatisch markieren",
                   command=self.auto_mark_all).pack(side="right")

        pw = ttk.PanedWindow(self, orient="horizontal")
        pw.pack(fill="both", expand=True, padx=10, pady=8)

        left = ttk.Frame(pw)
        pw.add(left, weight=1)
        flt = ttk.Frame(left)
        flt.pack(fill="x", pady=(0, 4))
        self.var_ftype = tk.StringVar(value=FILTER_TYPE[0])
        self.var_fkind = tk.StringVar(value=FILTER_KIND[0])
        self.var_fsize = tk.StringVar(value=next(iter(FILTER_SIZE)))
        for var, values, width in ((self.var_ftype, FILTER_TYPE, 14), (self.var_fkind, FILTER_KIND, 13),
                                   (self.var_fsize, list(FILTER_SIZE), 11)):
            cb = ttk.Combobox(flt, textvariable=var, values=values, state="readonly", width=width)
            cb.pack(side="left", padx=(0, 4))
            cb.bind("<<ComboboxSelected>>", lambda e: self._refresh_tree(self.current_group))
        self.lbl_filter = ttk.Label(left, text="", foreground=MUTED)
        self.lbl_filter.pack(side="bottom", fill="x", pady=(3, 0))
        cols = ("count", "kind", "saving", "marked")
        self.tree = ttk.Treeview(left, columns=cols, show="tree headings", selectmode="browse")
        self.tree.column("#0", width=90, stretch=False)
        self.tree.column("count", width=70, anchor="center", stretch=False)
        self.tree.column("kind", width=75, anchor="center", stretch=False)
        self.tree.column("saving", width=100, anchor="e", stretch=False)
        self.tree.column("marked", width=80, anchor="center", stretch=False)
        self._show_sort()
        tsb = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=tsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        tsb.pack(side="left", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)
        self.tree.tag_configure("done", foreground=MUTED)

        right = ttk.Frame(pw)
        pw.add(right, weight=4)
        head = ttk.Frame(right)
        head.pack(fill="x", pady=(0, 6))
        self.lbl_group = ttk.Label(head, text="", style="Title.TLabel")
        self.lbl_group.pack(side="left")
        self.btn_group_auto = ttk.Button(head, text="Diese Gruppe automatisch markieren",
                                         command=self.auto_mark_group, state="disabled")
        self.btn_group_auto.pack(side="right")
        self.btn_compare = ttk.Button(head, text="🔍 Groß vergleichen", command=self.open_compare,
                                      state="disabled")
        self.btn_compare.pack(side="right", padx=6)
        self.lbl_hint = ttk.Label(head, text="", foreground=MUTED)
        self.lbl_hint.pack(side="left", padx=(12, 0))

        cv_frame = ttk.Frame(right)
        cv_frame.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(cv_frame, bg=BG, highlightthickness=0, yscrollincrement=20)
        vsb = ttk.Scrollbar(cv_frame, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=vsb.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        vsb.pack(side="left", fill="y")
        self.cards_frame = tk.Frame(self.canvas, bg=BG)
        self.canvas_win = self.canvas.create_window((0, 0), window=self.cards_frame, anchor="nw")
        self.cards_frame.bind("<Configure>",
                              lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", self._on_canvas_resize)
        self.canvas.bind("<Enter>", lambda e: self.bind_all("<MouseWheel>", self._on_wheel))
        self.canvas.bind("<Leave>", lambda e: self.unbind_all("<MouseWheel>"))
        self._last_cols = 0
        self._show_placeholder("Hier erscheinen nach der Suche die gefundenen Duplikate.\n\n"
                               "Links eine Gruppe wählen – ein Klick auf ein Bild markiert es zum Löschen.")

    def _sync_options(self):
        self.cb_level.configure(state="readonly" if self.var_similar.get() else "disabled")

    # ------------------------------------------------------------ Einstellungen
    def _apply_settings(self, cfg):
        folders = cfg.get("ordner")
        for p in folders if isinstance(folders, list) else []:
            if isinstance(p, str) and p:
                self._add_path(p)
        for name, var in (("fotos", self.var_photos), ("videos", self.var_videos),
                          ("aehnliche", self.var_similar), ("cloud_ueberspringen", self.var_skipcloud)):
            if isinstance(cfg.get(name), bool):
                var.set(cfg[name])
        if cfg.get("aehnlichkeit") in LEVELS:
            self.var_level.set(cfg["aehnlichkeit"])
        if type(cfg.get("mindestgroesse_kb")) is int and cfg["mindestgroesse_kb"] >= 0:
            self.var_minkb.set(cfg["mindestgroesse_kb"])
        if cfg.get("maximiert") is True:
            self.state("zoomed")
        self._sync_options()

    def _store_settings(self):
        try:
            min_kb = max(0, int(self.var_minkb.get()))
        except (tk.TclError, ValueError):
            min_kb = 20
        save_settings({
            "ordner": list(self.folder_list.get(0, "end")), "fotos": self.var_photos.get(),
            "videos": self.var_videos.get(), "aehnliche": self.var_similar.get(),
            "aehnlichkeit": self.var_level.get(), "mindestgroesse_kb": min_kb,
            "cloud_ueberspringen": self.var_skipcloud.get(), "maximiert": self.state() == "zoomed"})

    def show_about(self):
        win = tk.Toplevel(self)
        win.title("Über die App")
        win.geometry("780x560")
        ttk.Button(win, text="Schließen", command=win.destroy).pack(side="bottom", pady=8)
        sb = ttk.Scrollbar(win)
        sb.pack(side="right", fill="y")
        box = tk.Text(win, wrap="word", font=ui_font(10), padx=14, pady=12, relief="flat",
                      yscrollcommand=sb.set)
        box.pack(fill="both", expand=True)
        sb.configure(command=box.yview)
        box.insert("end", about_text())
        box.configure(state="disabled")
        win.bind("<Escape>", lambda e: win.destroy())
        win.focus_set()
        return win

    def clear_cache(self):
        if self.busy:
            return
        if not messagebox.askyesno(APP_TITLE, "Suchgedächtnis leeren?\n\nDie nächste Suche prüft dann wieder "
                                              "alle Dateien von vorn. Deine Fotos und Videos bleiben unberührt."):
            return
        try:
            os.remove(cache_file())
        except FileNotFoundError:
            pass
        except OSError as e:
            messagebox.showerror(APP_TITLE, f"Das Suchgedächtnis konnte nicht geleert werden:\n{e}")
            return
        self.lbl_status.configure(text="Suchgedächtnis geleert.")

    # ------------------------------------------------------------ Ordner
    def _add_path(self, path):
        path = os.path.normpath(path)
        if path not in self.folder_list.get(0, "end"):
            self.folder_list.insert("end", path)

    def add_folder(self):
        path = filedialog.askdirectory(title="Ordner mit Fotos und Videos auswählen", mustexist=True)
        if path:
            self._add_path(path)

    def add_pictures(self):
        self._add_path(pictures_folder())

    def remove_folder(self):
        for i in reversed(self.folder_list.curselection()):
            self.folder_list.delete(i)

    # ------------------------------------------------------------ Suche
    def start_scan(self):
        chosen = self.folder_list.get(0, "end")
        folders = [f for f in chosen if os.path.isdir(f)]
        missing = [f for f in chosen if f not in folders]
        if missing:
            text = "Nicht erreichbar:\n" + "\n".join(f"• {f}" for f in missing[:10])
            if not folders:
                messagebox.showwarning(APP_TITLE, text + "\n\nIst das Laufwerk verbunden?")
                return
            if not messagebox.askyesno(APP_TITLE, text + "\n\nNur in den übrigen Ordnern suchen?"):
                return
        if not folders:
            messagebox.showinfo(APP_TITLE, "Bitte zuerst mindestens einen Ordner hinzufügen.")
            return
        if not (self.var_photos.get() or self.var_videos.get()):
            messagebox.showinfo(APP_TITLE, "Bitte bei „Suchen nach“ Fotos, Videos oder beides ankreuzen.")
            return
        try:
            min_kb = max(0, int(self.var_minkb.get()))
        except (tk.TclError, ValueError):
            min_kb = 0
        self._store_settings()
        self._reset_results()
        self.scanner = Scanner(folders, self.q, similar=self.var_similar.get(),
                               threshold=LEVELS.get(self.var_level.get(), 3),
                               min_bytes=min_kb * 1024, skip_cloud=self.var_skipcloud.get(),
                               photos=self.var_photos.get(), videos=self.var_videos.get(),
                               cache_path=cache_file())
        self._set_busy(True)
        self.scanner.start()

    def cancel_scan(self):
        if self.scanner and self.scanner.is_alive():
            self.scanner.cancel.set()
            self.btn_cancel.configure(state="disabled")
            self.lbl_status.configure(text="Breche ab – die bisher gefundenen Duplikate werden gleich angezeigt …")

    def _set_busy(self, busy):
        self.busy = busy
        self.btn_scan.configure(state="disabled" if busy else "normal")
        self.btn_cancel.configure(state="normal" if busy else "disabled")
        self.btn_delete.configure(state="disabled" if busy else "normal")
        self.btn_forget.configure(state="disabled" if busy else "normal")
        if not busy:
            self.progress.stop()
            self.progress.configure(mode="determinate")

    def _reset_results(self):
        self.groups = []
        self.by_path = {}
        self.marked.clear()
        self.var_ftype.set(FILTER_TYPE[0])
        self.var_fkind.set(FILTER_KIND[0])
        self.var_fsize.set(next(iter(FILTER_SIZE)))
        self.visible = []
        self.lbl_filter.configure(text="")
        self._no_group()
        self.tree.delete(*self.tree.get_children())
        self._show_placeholder("Suche läuft …")
        self._update_summary()

    # ------------------------------------------------------------ Nachrichten aus Threads
    def _poll(self):
        try:
            for _ in range(200):
                self._handle(self.q.get_nowait())
        except queue.Empty:
            pass
        self.after(80, self._poll)

    def _handle(self, msg):
        kind = msg[0]
        if kind == "status":
            self.lbl_status.configure(text=msg[1])
        elif kind == "indeterminate":
            self.progress.configure(mode="indeterminate")
            self.progress.start(12)
        elif kind == "progress":
            _, label, done, total = msg
            if str(self.progress.cget("mode")) != "determinate":
                self.progress.stop()
                self.progress.configure(mode="determinate")
            self.progress.configure(maximum=max(1, total), value=done)
            self.lbl_status.configure(text=f"{label}: {fmt_int(done)} von {fmt_int(total)} Dateien")
        elif kind == "done":
            self._set_busy(False)
            self._on_scan_done(msg[1], msg[2])
        elif kind == "cancelled":
            self._set_busy(False)
            self.progress.configure(value=0)
            self.lbl_status.configure(text="Suche abgebrochen.")
            self._show_placeholder("Suche abgebrochen.")
        elif kind == "error":
            self._set_busy(False)
            self.lbl_status.configure(text="Fehler bei der Suche.")
            messagebox.showerror(APP_TITLE, "Bei der Suche ist ein Fehler aufgetreten:\n\n" + msg[1][-1500:])
        elif kind == "compare":
            if msg[1].winfo_exists():
                msg[1].loaded(*msg[2:])
        elif kind == "thumb":
            _, req, path, img, dims = msg
            self._cache_thumb(path, img, dims)
            if req == self.thumb_req:
                self._apply_thumb(path, img, dims)

    def _on_scan_done(self, groups, stats):
        cancelled = stats.get("cancelled", False)
        self.groups = groups
        self.by_path = {f.path: f for g in groups for f in g["files"]}
        if not cancelled:
            self.progress.configure(value=self.progress.cget("maximum"))
        # identische Kopien sind sicher -> direkt vormerken (bestes Exemplar bleibt)
        for g in groups:
            if g["identical"]:
                self.marked.update(f.path for f in g["files"][1:])
        self._refresh_tree()
        saving = sum(g["saving"] for g in groups)
        n_dupes = sum(len(g["files"]) - 1 for g in groups)
        n_photos = stats["files"] - stats["videos"]
        checked = " und ".join(f"{fmt_int(n)} {name}" for n, name in
                               ((n_photos, "Fotos"), (stats["videos"], "Videos")) if n) or "0 Dateien"
        if cancelled:
            if stats.get("stage") == "collect":
                text = (f"Suche abgebrochen, während noch Dateien gesucht wurden "
                        f"({fmt_int(stats['files'])} gefunden) – es wurde noch nichts verglichen.")
            else:
                text = (f"Suche abgebrochen – Zwischenergebnis: {fmt_int(len(groups))} Gruppen "
                        f"({fmt_int(n_dupes)} überflüssige Kopien), bis zu {human_size(saving)} freizugeben. "
                        f"Weitere Duplikate sind möglich.")
        else:
            text = (f"Fertig in {stats.get('seconds', 0):.0f} s: {checked} geprüft, "
                    f"{fmt_int(len(groups))} Gruppen ({fmt_int(n_dupes)} überflüssige Kopien) gefunden – "
                    f"bis zu {human_size(saving)} freizugeben.")
        if stats["cached"] and not (cancelled and stats.get("stage") == "collect"):
            text += f"  ({fmt_int(stats['cached'])} aus dem Suchgedächtnis)"
        if stats["cloud_skipped"]:
            text += f"  ({fmt_int(stats['cloud_skipped'])} Nur-online-Dateien übersprungen)"
        if stats["libraries"]:
            text += f"  ({fmt_int(stats['libraries'])} Mediathek(en) übersprungen)"
        if stats["denied"]:
            text += f"  (⚠ kein Zugriff auf {fmt_int(stats['denied'])} Ordner)"
        self.lbl_status.configure(text=text)
        if not groups:
            self._show_placeholder("Suche abgebrochen – bis dahin wurden keine Duplikate gefunden."
                                   if cancelled else "Keine Duplikate gefunden. 🎉")
            return
        if any(g["identical"] for g in groups):
            messagebox.showinfo(
                APP_TITLE,
                ("Suche abgebrochen. Angezeigt werden die bis dahin gefundenen Duplikate.\n\n"
                 if cancelled else "Suche abgeschlossen.\n\n") +
                "Identische Kopien wurden bereits zum Löschen markiert – das beste Exemplar "
                "jeder Gruppe (★) bleibt erhalten.\n\n"
                "Ähnliche Fotos und Videos sind NICHT markiert. Bitte prüfe sie selbst oder nutze "
                "„Angezeigte Gruppen automatisch markieren“.\n\n"
                "Gelöscht wird erst, wenn du auf „Markierte löschen …“ klickst.")

    # ------------------------------------------------------------ Gruppenliste
    HEADINGS = (("#0", "Gruppe"), ("count", "Anzahl"), ("kind", "Art"), ("saving", "Einsparung"),
                ("marked", "Markiert"))

    def _show_sort(self):
        for col, text in self.HEADINGS:
            arrow = (" ▼" if self.sort[1] else " ▲") if col == self.sort[0] else ""
            self.tree.heading(col, text=text + arrow, command=lambda c=col: self.sort_by(c))

    def sort_by(self, col):
        # erneuter Klick dreht die Richtung um; Zahlen beginnen mit dem größten Wert
        descending = not self.sort[1] if col == self.sort[0] else col in ("count", "saving", "marked")
        self.sort = (col, descending)
        self._show_sort()
        self._refresh_tree(self.current_group)

    def _filtered(self):
        ftype, fkind = self.var_ftype.get(), self.var_fkind.get()
        min_bytes = FILTER_SIZE.get(self.var_fsize.get(), 0) * 1024 * 1024
        out = []
        for i, g in enumerate(self.groups):
            video = g["files"][0].video
            if (ftype == FILTER_TYPE[1] and video) or (ftype == FILTER_TYPE[2] and not video):
                continue
            if (fkind == FILTER_KIND[1] and not g["identical"]) or (fkind == FILTER_KIND[2] and g["identical"]):
                continue
            if g["saving"] >= min_bytes:
                out.append(i)
        keys = {"#0": lambda i: i, "count": lambda i: len(self.groups[i]["files"]),
                "kind": lambda i: not self.groups[i]["identical"], "saving": lambda i: self.groups[i]["saving"],
                "marked": lambda i: self._marked_in(self.groups[i])}
        out.sort(key=keys[self.sort[0]], reverse=self.sort[1])
        return out

    def _no_group(self):
        self._close_compare()
        self.current_group = None
        self.btn_group_auto.configure(state="disabled")
        self.btn_compare.configure(state="disabled")
        self.lbl_group.configure(text="")
        self.lbl_hint.configure(text="")

    def _refresh_tree(self, keep_selection=None):
        self.tree.delete(*self.tree.get_children())
        self.visible = self._filtered()
        for i in self.visible:
            g = self.groups[i]
            self.tree.insert("", "end", iid=str(i), text=f"Gruppe {i + 1}",
                             values=(len(g["files"]), "identisch" if g["identical"] else "ähnlich",
                                     human_size(g["saving"]), self._marked_in(g)))
            self._style_tree_row(i)
        self._update_summary()
        hidden = len(self.groups) - len(self.visible)
        self.lbl_filter.configure(text=f"{fmt_int(len(self.visible))} von {fmt_int(len(self.groups))} "
                                       "Gruppen angezeigt" if hidden else "")
        if self.visible:
            sel = str(keep_selection if keep_selection in self.visible else self.visible[0])
            self.tree.selection_set(sel)
            self.tree.see(sel)
        else:
            self._no_group()
            self._show_placeholder("Keine Gruppe passt zu diesem Filter." if self.groups
                                   else "Keine Duplikate mehr vorhanden. 🎉")

    def _marked_in(self, g):
        return sum(1 for f in g["files"] if f.path in self.marked)

    def _style_tree_row(self, gi):
        if not self.tree.exists(str(gi)):
            return
        g = self.groups[gi]
        n = self._marked_in(g)
        self.tree.set(str(gi), "marked", n)
        self.tree.item(str(gi), tags=("done",) if n == len(g["files"]) - 1 else ())

    def _on_tree_select(self, _e=None):
        sel = self.tree.selection()
        if sel:
            self.show_group(int(sel[0]))

    # ------------------------------------------------------------ Bildkarten
    def _clear_cards(self):
        for w in self.cards_frame.winfo_children():
            w.destroy()
        self.cards.clear()

    def _show_placeholder(self, text):
        self._clear_cards()
        tk.Label(self.cards_frame, text=text, bg=BG, fg=MUTED, font=ui_font(11),
                 justify="center").grid(row=0, column=0, padx=40, pady=60)

    def open_compare(self):
        if self.current_group is not None:
            self._close_compare()
            self.compare = CompareWindow(self, self.groups[self.current_group]["files"])

    def _close_compare(self):
        if self.compare is not None and self.compare.winfo_exists():
            self.compare.destroy()
        self.compare = None

    def show_group(self, gi):
        self._close_compare()
        self.current_group = gi
        g = self.groups[gi]
        self._clear_cards()
        kind = ("identische Kopien" if g["identical"]
                else "ähnliche Videos" if g["files"][0].video else "ähnliche Fotos")
        self.lbl_group.configure(
            text=f"Gruppe {gi + 1}: {len(g['files'])} {kind}")
        self.lbl_hint.configure(text="Klick = markieren")
        self.btn_group_auto.configure(state="normal")
        self.btn_compare.configure(state="normal")
        for i, f in enumerate(g["files"]):
            self._make_card(f, best=(i == 0))
        self._last_cols = 0
        self._layout_cards()
        self.canvas.yview_moveto(0)
        self._request_thumbs([f.path for f in g["files"]])

    def _make_card(self, f, best):
        tp = self.thumb_px
        card = tk.Frame(self.cards_frame, bg=CARD_BG, highlightthickness=2,
                        highlightbackground=CARD_BORDER)
        holder = tk.Frame(card, width=tp, height=tp, bg=THUMB_BG)
        holder.pack_propagate(False)
        holder.pack(padx=8, pady=(8, 4))
        img_lbl = tk.Label(holder, text="Lade …", bg=THUMB_BG, fg=MUTED, cursor="hand2")
        img_lbl.pack(fill="both", expand=True)

        keep_lbl = tk.Label(card, text="★ Empfohlen zum Behalten" if best else " ",
                            bg=CARD_BG, fg=KEEP_FG, font=ui_font(9, "bold"), anchor="w")
        keep_lbl.pack(fill="x", padx=8)

        var = tk.BooleanVar(value=f.path in self.marked)
        cb = tk.Checkbutton(card, text="Löschen", variable=var, bg=CARD_BG, activebackground=CARD_BG,
                            font=ui_font(10, "bold"), anchor="w",
                            command=lambda p=f.path, v=var: self._set_mark(p, v.get()))
        cb.pack(fill="x", padx=4)

        name = tk.Label(card, text=os.path.basename(f.path), bg=CARD_BG, font=ui_font(9, "bold"),
                        anchor="w", justify="left", wraplength=tp)
        name.pack(fill="x", padx=8)
        folder = tk.Label(card, text=os.path.dirname(f.path), bg=CARD_BG, fg=MUTED, font=ui_font(8),
                          anchor="w", justify="left", wraplength=tp)
        folder.pack(fill="x", padx=8)
        info = tk.Label(card, text=self._info_text(f), bg=CARD_BG, font=ui_font(9),
                        anchor="w", justify="left", wraplength=tp)
        info.pack(fill="x", padx=8, pady=(2, 0))

        btns = tk.Frame(card, bg=CARD_BG)
        btns.pack(fill="x", padx=8, pady=(4, 8))
        ttk.Button(btns, text="Öffnen", command=lambda p=f.path: open_file(p)).pack(side="left")
        ttk.Button(btns, text="Im Finder zeigen" if IS_MAC else "Im Ordner zeigen",
                   command=lambda p=f.path: show_in_explorer(p)).pack(side="left", padx=(4, 0))

        def toggle(_e=None, p=f.path, v=var):
            v.set(not v.get())
            self._set_mark(p, v.get())

        img_lbl.bind("<Button-1>", toggle)
        self.cards[f.path] = {"card": card, "img": img_lbl, "var": var, "info": info,
                              "colored": [card, keep_lbl, cb, name, folder, info, btns]}
        self._style_card(f.path)

    def _info_text(self, f):
        parts = [human_size(f.size)]
        if f.video:
            parts.insert(0, "▶ " + fmt_duration(f.duration) if f.duration else "▶ Video")
        if f.w and f.h:
            parts.append(f"{f.w} × {f.h}")
        parts.append(time.strftime("%d.%m.%Y %H:%M", time.localtime(f.mtime)))
        return "  ·  ".join(parts)

    def _style_card(self, path):
        c = self.cards.get(path)
        if not c:
            return
        marked = path in self.marked
        bg = MARK_BG if marked else CARD_BG
        c["card"].configure(highlightbackground=MARK_BORDER if marked else CARD_BORDER)
        for w in c["colored"]:
            w.configure(bg=bg)
            if isinstance(w, tk.Checkbutton):
                w.configure(activebackground=bg, fg=MARK_BORDER if marked else "black")

    def _layout_cards(self):
        width = max(1, self.canvas.winfo_width())
        cols = max(1, width // (self.thumb_px + 36))
        if cols == self._last_cols:
            return
        self._last_cols = cols
        for i, c in enumerate(self.cards.values()):
            c["card"].grid(row=i // cols, column=i % cols, padx=8, pady=8, sticky="n")

    def _on_canvas_resize(self, e):
        self.canvas.itemconfigure(self.canvas_win, width=e.width)
        self._layout_cards()

    def _on_wheel(self, e):
        self.canvas.yview_scroll(-e.delta if IS_MAC and abs(e.delta) < 120 else int(-e.delta / 120) * 3, "units")

    # ------------------------------------------------------------ Vorschaubilder
    def _request_thumbs(self, paths):
        self.thumb_req += 1
        req = self.thumb_req
        todo = []
        for p in paths:
            if p in self.thumb_cache:
                self.thumb_cache.move_to_end(p)
                self._apply_thumb(p, *self.thumb_cache[p])
            else:
                todo.append(p)
        if todo:
            threading.Thread(target=self._thumb_worker, args=(req, todo), daemon=True).start()

    def _thumb_worker(self, req, paths):
        for p in paths:
            if req != self.thumb_req:
                return
            img, dims = load_thumbnail(p, self.thumb_px)
            self.q.put(("thumb", req, p, img, dims))

    def _cache_thumb(self, path, img, dims):
        self.thumb_cache[path] = (img, dims)
        self.thumb_cache.move_to_end(path)
        while len(self.thumb_cache) > 400:
            self.thumb_cache.popitem(last=False)

    def _apply_thumb(self, path, img, dims):
        c = self.cards.get(path)
        if not c:
            return
        f = self.by_path.get(path)
        if f and dims and not f.w:
            f.w, f.h = dims[:2]
            if f.video:
                f.duration = dims[2]
            c["info"].configure(text=self._info_text(f))
        if img is None:
            c["img"].configure(text="Keine Vorschau\nverfügbar", image="")
            return
        photo = ImageTk.PhotoImage(img)
        c["img"].configure(image=photo, text="")
        c["img"].image = photo

    # ------------------------------------------------------------ Markieren
    def _set_mark(self, path, on):
        if on:
            self.marked.add(path)
        else:
            self.marked.discard(path)
        self._style_card(path)
        if self.current_group is not None:
            self._style_tree_row(self.current_group)
        self._update_summary()

    def _sync_visible_marks(self):
        for p, c in self.cards.items():
            c["var"].set(p in self.marked)
            self._style_card(p)

    def auto_mark_group(self):
        if self.current_group is None:
            return
        g = self.groups[self.current_group]
        self.marked.difference_update(f.path for f in g["files"])
        self.marked.update(f.path for f in g["files"][1:])
        self._style_tree_row(self.current_group)
        self._sync_visible_marks()
        self._update_summary()

    def auto_mark_all(self):
        for g in (self.groups[i] for i in self.visible):
            self.marked.difference_update(f.path for f in g["files"])
            self.marked.update(f.path for f in g["files"][1:])
        for i in range(len(self.groups)):
            self._style_tree_row(i)
        self._sync_visible_marks()
        self._update_summary()

    def clear_marks(self):
        self.marked.clear()
        for i in range(len(self.groups)):
            self._style_tree_row(i)
        self._sync_visible_marks()
        self._update_summary()

    def _shown_marked(self):
        """Markierte Dateien der angezeigten Gruppen; nur diese werden gelöscht."""
        return [f for i in self.visible for f in self.groups[i]["files"] if f.path in self.marked]

    def _update_summary(self):
        if self.compare is not None and self.compare.winfo_exists():
            self.compare.sync_marks()
        shown = self._shown_marked()
        hidden = len(self.marked) - len(shown)
        text = (f"{fmt_int(len(shown))} Datei(en) markiert  ·  {human_size(sum(f.size for f in shown))} werden frei"
                if shown else "Nichts markiert.")
        if hidden:
            text += f"  (+ {fmt_int(hidden)} ausgeblendet)"
        self.lbl_marked.configure(text=text)

    # ------------------------------------------------------------ Löschen
    def delete_marked(self):
        if self.busy:
            return
        files = self._shown_marked()
        if not files:
            messagebox.showinfo(APP_TITLE, "Es ist nichts markiert.")
            return
        self._close_compare()
        hidden = len(self.marked) - len(files)
        warn = (f"\n\n{fmt_int(hidden)} markierte Datei(en) in ausgeblendeten Gruppen bleiben unberührt."
                if hidden else "")
        shown_groups = [self.groups[i] for i in self.visible]
        all_gone = sum(1 for g in shown_groups if all(f.path in self.marked for f in g["files"]))
        if all_gone:
            warn += (f"\n\n⚠ ACHTUNG: In {all_gone} Gruppe(n) sind ALLE Dateien markiert – "
                    "davon bliebe keine einzige Kopie übrig!")
        recyclable, permanent = split_by_recycle_bin(files)

        def size_of(lst):
            return human_size(sum(f.size for f in lst))

        if recyclable and not messagebox.askyesno(
                APP_TITLE,
                f"{fmt_int(len(recyclable))} Datei(en) ({size_of(recyclable)}) in den Papierkorb verschieben?\n\n"
                "Du kannst sie dort bei Bedarf wiederherstellen." + warn,
                icon="warning" if all_gone else "question"):
            return
        if permanent and not messagebox.askyesno(
                APP_TITLE,
                f"⚠ {fmt_int(len(permanent))} Datei(en) ({size_of(permanent)}) passen NICHT in den Papierkorb – "
                + ("sie liegen auf einem Netzlaufwerk.\n\n" if IS_MAC else
                   "sie liegen auf einem Netzlaufwerk oder USB-Stick, oder der Papierkorb hat dafür "
                   "nicht genug Platz.\n\n") +
                "Diese Dateien ENDGÜLTIG löschen? Das lässt sich nicht rückgängig machen.\n\n"
                "Bei „Nein“ bleiben sie unverändert erhalten." + warn,
                icon="warning", default="no"):
            permanent = []
        jobs = [(f.path, True) for f in recyclable] + [(f.path, False) for f in permanent]
        if not jobs:
            return

        keepers = {}  # Datei -> Exemplare ihrer Gruppe, die übrig bleiben sollen
        for g in shown_groups:
            rest = [f for f in g["files"] if f.path not in self.marked]
            for f in g["files"]:
                keepers[f.path] = rest

        self._set_busy(True)
        self.btn_cancel.configure(state="disabled")
        self.progress.stop()
        self.progress.configure(mode="determinate", maximum=len(jobs), value=0)
        deleted, failed = [], []
        for i, (p, recycle) in enumerate(jobs, 1):
            try:
                check_before_delete(self.by_path[p], keepers[p])
                if recycle:
                    move_to_recycle_bin(p)
                else:
                    os.remove(p)
                deleted.append(p)
            except Exception as e:
                failed.append((p, str(e)))
            if i % 5 == 0 or i == len(jobs):
                self.progress.configure(value=i)
                self.lbl_status.configure(text=f"Lösche … {i} von {len(jobs)}")
                self.update()
        self._set_busy(False)

        if deleted:
            cache = HashCache(cache_file())
            cache.forget(deleted)
            cache.close()
        freed = sum(self.by_path[p].size for p in deleted)
        gone = set(deleted)
        self.marked.difference_update(gone)
        new_groups = []
        for g in self.groups:
            rest = [f for f in g["files"] if f.path not in gone]
            if len(rest) >= 2:
                new_groups.append(make_group(rest, g["identical"]))
        for p in gone:
            self.by_path.pop(p, None)
            self.thumb_cache.pop(p, None)
        self.groups = new_groups
        self.by_path = {f.path: f for g in self.groups for f in g["files"]}
        self.marked.intersection_update(self.by_path)
        self._refresh_tree(keep_selection=self.current_group)

        n_perm = sum(1 for f in permanent if f.path in gone)
        parts = []
        if len(deleted) > n_perm:
            parts.append(f"{fmt_int(len(deleted) - n_perm)} Datei(en) in den Papierkorb verschoben")
        if n_perm:
            parts.append(f"{fmt_int(n_perm)} Datei(en) endgültig gelöscht")
        text = f"{' und '.join(parts) or 'Nichts gelöscht'} – {human_size(freed)}."
        self.lbl_status.configure(text=text)
        if failed:
            details = "\n".join(f"• {os.path.basename(p)}: {err}" for p, err in failed[:15])
            messagebox.showwarning(APP_TITLE, f"{text}\n\n{len(failed)} Datei(en) konnten nicht "
                                              f"gelöscht werden:\n{details}")
        else:
            tip = ("\n\nTipp: Leere den Papierkorb, damit der Speicher tatsächlich frei wird."
                   if len(deleted) > n_perm else "")
            messagebox.showinfo(APP_TITLE, text + tip)

    def _on_close(self):
        self._store_settings()
        if self.scanner and self.scanner.is_alive():
            self.scanner.cancel.set()
            self.withdraw()
            self.scanner.join(5)  # Zwischenstand noch ins Suchgedächtnis schreiben lassen
        self.destroy()


def self_test(folder, report):
    """Sucht ohne Fenster und schreibt das Ergebnis in eine Textdatei (löscht nichts)."""
    out = queue.Queue()
    Scanner([folder], out).run()
    while (msg := out.get())[0] not in ("done", "error"):
        pass
    with open(report, "w", encoding="utf-8") as fh:
        fh.write(f"{msg[0]} Videos verfügbar: {VIDEO_OK}, HEIC verfügbar: {HEIF_OK}, Lizenztexte: {len(about_text()) > 100_000}\n")
        for g in msg[1] if msg[0] == "done" else []:
            fh.write(("identisch: " if g["identical"] else "ähnlich: ")
                     + ", ".join(os.path.basename(f.path) for f in g["files"])
                     + f" | Vorschau: {load_thumbnail(g['files'][0].path, 200)[0] is not None}\n")


def main():
    if len(sys.argv) == 4 and sys.argv[1] == "--selbsttest":
        return self_test(sys.argv[2], sys.argv[3])
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("FotoDuplikateFinder")
    except Exception:
        pass
    App().mainloop()


if __name__ == "__main__":
    main()
