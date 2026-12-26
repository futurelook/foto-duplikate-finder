# Baut die Windows-Fassung fuer den Installer (Ordner statt Einzeldatei, startet deshalb schnell):
#   python -m PyInstaller --noconfirm windows/FotoDuplikateFinder.spec
import os
ROOT = os.path.dirname(SPECPATH)
a = Analysis([os.path.join(ROOT, "foto_duplikate.py")], pathex=[ROOT],
             datas=[(os.path.join(ROOT, "icon.ico"), "."), (os.path.join(ROOT, "LICENSE"), "."),
                    (os.path.join(ROOT, "lizenzen"), "lizenzen")])
exe = EXE(PYZ(a.pure), a.scripts, exclude_binaries=True, name="Foto-Duplikate-Finder", console=False,
          icon=os.path.join(ROOT, "icon.ico"))
COLLECT(exe, a.binaries, a.datas, name="Foto-Duplikate-Finder")
