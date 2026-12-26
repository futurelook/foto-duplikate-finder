"""Prüft die Mac-Fassung auf einem GitHub-Rechner mit künstlichen Testdateien (löscht dort wirklich)."""
import os, queue, random, shutil, subprocess, sys, tempfile, time, traceback
OUT = os.path.abspath(sys.argv[1]); os.makedirs(OUT, exist_ok=True)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import foto_duplikate as fd
from PIL import Image, ImageDraw, ImageGrab
import av
B = os.path.realpath(tempfile.mkdtemp()); fd.DATA_DIR = os.path.join(B, "daten"); F = os.path.join(B, "fotos"); os.makedirs(F + "/b")
bad = 0
def ok(name, cond, extra=""):
    global bad; bad += not cond; print("PASS" if cond else "FAIL", name, extra, flush=True)
def pic(seed, w=900, h=600):
    r = random.Random(seed); im = Image.new("RGB", (w, h), tuple(r.randrange(256) for _ in "rgb")); d = ImageDraw.Draw(im)
    for _ in range(14):
        x, y = r.randrange(w), r.randrange(h); d.ellipse((x - 150, y - 100, x + 150, y + 100), fill=tuple(r.randrange(256) for _ in "rgb"))
    return im
for n in range(6): pic(n).save(f"{F}/{n}.jpg", quality=92)
shutil.copy2(F + "/0.jpg", F + "/b/0_kopie.jpg"); shutil.copy2(F + "/1.jpg", F + "/b/1_kopie.jpg")
pic(2).resize((450, 300)).save(F + "/b/2_klein.jpg"); pic(3).save(F + "/b/3.heic", quality=85)
os.symlink(F + "/4.jpg", F + "/b/4_verweis.jpg"); os.link(F + "/5.jpg", F + "/b/5_hardlink.jpg")
os.makedirs(F + "/Meine.photoslibrary/originals"); shutil.copy2(F + "/4.jpg", F + "/Meine.photoslibrary/originals/4.jpg")
def video(path, size, rate):
    with av.open(path, "w") as c:
        s = c.add_stream("libx264", rate=15); s.width, s.height, s.pix_fmt, s.bit_rate = *size, "yuv420p", rate; big = pic(99, 1600, 900)
        for i in range(75): 
            for p in s.encode(av.VideoFrame.from_image(big.crop((i * 8, i * 4, i * 8 + 960, i * 4 + 540)).resize(size))): c.mux(p)
        for p in s.encode(): c.mux(p)
video(F + "/v.mp4", (960, 540), 3_000_000); video(F + "/b/v_klein.mp4", (480, 270), 500_000)
def scan(folders):
    q = queue.Queue(); fd.Scanner(folders, q, cache_path=fd.cache_file()).run()
    while (m := q.get())[0] not in ("done", "error"): pass
    if m[0] == "error": raise SystemExit(m[1])
    return sorted((g["identical"], sorted(os.path.basename(f.path) for f in g["files"])) for g in m[1]), m[2]
os.symlink(F, B + "/zweiter_weg")
want = [(False, ["2.jpg", "2_klein.jpg"]), (False, ["3.heic", "3.jpg"]), (False, ["v.mp4", "v_klein.mp4"]), (True, ["0.jpg", "0_kopie.jpg"]), (True, ["1.jpg", "1_kopie.jpg"])]
g, st = scan([F, B + "/zweiter_weg"]); ok("Suche; Verweise, Hardlinks, zweiter Pfad und Mediathek ausgelassen", g == want, (g, st))
g, st = scan([F]); ok("Suchgedaechtnis", g == want and st["cached"] >= 10, st["cached"])
g, st = scan([F + "/Meine.photoslibrary/originals"]); ok("Ordner in Mediathek gesperrt", not g and st["libraries"] == 1 and st["files"] == 0)
ok("HEIC und Video verfuegbar", fd.HEIF_OK and fd.VIDEO_OK); ok("lokales Laufwerk", fd.mac_volume_is_local(F + "/0.jpg")); ok("unbekannter Pfad gilt nicht als lokal", not fd.mac_volume_is_local("/gibt/es/nicht.jpg"))
os.makedirs(B + "/zu"); os.chmod(B + "/zu", 0); g, st = scan([B + "/zu"]); ok("gesperrter Ordner gemeldet", st["denied"] == 1); os.chmod(B + "/zu", 0o755)
# echter Papierkorb: Datei muss mit gleichem Inhalt dort wiederzufinden sein
t = f"{B}/papierkorb_test_{os.getpid()}.jpg"; shutil.copy2(F + "/0.jpg", t); data = open(t, "rb").read(); fd.move_to_recycle_bin(t)
z = os.path.join(os.path.expanduser("~/.Trash"), os.path.basename(t)); 
try: found = open(z, "rb").read() == data
except OSError as e: found = f"nicht lesbar: {e}"
ok("Papierkorb wiederherstellbar", not os.path.exists(t) and found is True, found)
try: fd.move_to_recycle_bin(B + "/fehlt.jpg"); ok("Fehler bei fehlender Datei", False)
except OSError as e: ok("Fehler bei fehlender Datei", True, e)
# Netzlaufwerk: gilt als "kein Papierkorb", Loeschen nur nach Ja
# Oberflaeche
log, ans = [], [True]
fd.messagebox.showinfo = fd.messagebox.showwarning = lambda *a, **k: log.append(a[1]); fd.messagebox.askyesno = lambda *a, **k: (log.append(a[1]), ans[0])[1]
a = fd.App(); print("Tk", a.tk.call("info", "patchlevel"))
def boom(*e): traceback.print_exception(*e); ok("keine Ausnahme in der Oberflaeche", False, e[1])
a.report_callback_exception = boom; a._add_path(F); a.var_minkb.set(0)
def pump(s, until=lambda: False):
    end = time.time() + s
    while time.time() < end and not until(): a.update(); time.sleep(.01)
def shot(w, name):
    w.lift(); w.attributes("-topmost", True); pump(1.5)
    try: ImageGrab.grab().save(f"{OUT}/{name}.png")
    except Exception as e: print("kein Bildschirmfoto:", e)
w = a.show_about(); pump(.5); shot(w, "ueber"); w.destroy(); ok("Lizenztexte", len(fd.about_text()) > 100000); a.attributes("-topmost", False); pump(1); ok("Fenster passt auf den Bildschirm", a.winfo_rootx() + a.winfo_width() <= a.winfo_screenwidth() and a.winfo_rooty() + a.winfo_height() <= a.winfo_screenheight(), a.geometry()); a.start_scan(); pump(60, lambda: not a.busy); pump(1); ok("Oberflaeche: Suche", len(a.groups) == 5, a.lbl_status.cget("text")); shot(a, "liste")
gi = next(i for i, g in enumerate(a.groups) if any(f.path.endswith("3.heic") for f in g["files"])); a.tree.selection_set(str(gi)); pump(.5); a.open_compare(); w = a.compare
pump(15, lambda: all(s["img"] for s in w.sides)); ok("grosser Vergleich mit HEIC", all(s["img"] for s in w.sides))
class E: x, y, delta = 200, 150, 3
for _ in range(8): w.on_wheel(E, 0)
ok("Zoom", w.zoom > 2, w.zoom); shot(w, "vergleich"); w.destroy(); a.attributes("-topmost", False)
local = fd.mac_volume_is_local; n = lambda: sum(f.endswith((".jpg", ".heic", ".mp4")) for _, _, x in os.walk(F) for f in x)
before = n(); fd.mac_volume_is_local = lambda p: False; ans[0] = False; a.delete_marked(); ok("Netzlaufwerk: Nein loescht nichts", n() == before and "ENDGÜLTIG" in log[-1], log[-1][:120])
fd.mac_volume_is_local = local; ans[0] = True; a.delete_marked(); ok("Loeschen in den Papierkorb", n() == before - 2 and os.path.exists(F + "/0.jpg") + os.path.exists(F + "/b/0_kopie.jpg") == 1, a.lbl_status.cget("text"))
a.tk.call("tk::mac::Quit"); ok("Beenden speichert Einstellungen", fd.load_settings().get("ordner") == [F])
print("ERGEBNIS:", "alles bestanden" if not bad else f"{bad} Fehler"); sys.exit(bool(bad))
