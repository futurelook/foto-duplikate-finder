# Baut die Mac-App: python -m PyInstaller --noconfirm mac/FotoDuplikateFinder.spec
import os
ROOT = os.path.dirname(SPECPATH)
a = Analysis([os.path.join(ROOT, "foto_duplikate.py")], pathex=[ROOT],
             datas=[(os.path.join(ROOT, "LICENSE"), "."), (os.path.join(ROOT, "lizenzen"), "lizenzen")])
exe = EXE(PYZ(a.pure), a.scripts, exclude_binaries=True, name="Foto-Duplikate-Finder", console=False,
          target_arch="arm64")
ZUGRIFF = "Damit die App hier nach doppelten Fotos und Videos suchen kann."
app = BUNDLE(COLLECT(exe, a.binaries, a.datas, name="Foto-Duplikate-Finder"),
             name="Foto-Duplikate-Finder.app", icon=os.path.join(ROOT, "icon.ico"),
             bundle_identifier="net.futurelook.fotoduplikatefinder", version="1.6",
             info_plist={"LSMinimumSystemVersion": "14.0", "NSHighResolutionCapable": True,
                         "NSRequiresAquaSystemAppearance": True,  # helle Farben auch im Dunkelmodus
                         "CFBundleDevelopmentRegion": "de",
                         **{f"NS{k}UsageDescription": ZUGRIFF for k in (
                             "DesktopFolder", "DocumentsFolder", "DownloadsFolder", "NetworkVolumes",
                             "RemovableVolumes")}})
