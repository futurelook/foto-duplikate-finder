# Installiert still, prueft die App, misst die Startzeit und deinstalliert wieder.
param([string]$Setup, [string]$Version)
$ErrorActionPreference = 'Stop'
$script:fehler = 0
function Ok($name, $bedingung, $info = '') { if ($bedingung) { "PASS $name $info" } else { "FAIL $name $info"; $script:fehler++ } }
$ziel = "$env:LOCALAPPDATA\Programs\Foto-Duplikate-Finder"; $exe = "$ziel\Foto-Duplikate-Finder.exe"
$start = [Environment]::GetFolderPath('Programs') + '\Foto-Duplikate-Finder.lnk'; $desk = [Environment]::GetFolderPath('Desktop') + '\Foto-Duplikate-Finder.lnk'
function Installiere { (Start-Process $Setup '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /CURRENTUSER /TASKS=desktopicon /LOG=setup.log' -Wait -PassThru).ExitCode }
Ok 'Installation' ((Installiere) -eq 0)
Ok 'Programm, Startmenue und Desktop' ((Test-Path $exe) -and (Test-Path $start) -and (Test-Path $desk)) $ziel
$e = Get-ChildItem HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall | Get-ItemProperty | Where-Object DisplayName -like 'Foto-Duplikate-Finder*'
Ok 'Eintrag unter Installierte Apps' ($e.DisplayVersion -eq $Version) $e.DisplayName
$t = Join-Path $PWD 'probe'; New-Item -ItemType Directory -Force $t | Out-Null
python -c "from PIL import Image; import sys, pillow_heif; pillow_heif.register_heif_opener(); i = Image.effect_mandelbrot((900, 600), (-2, -1.2, 1, 1.2), 60).convert('RGB'); i.save(sys.argv[1] + '/a.jpg', quality=95); i.save(sys.argv[1] + '/b.heic', quality=85)" $t
foreach ($n in 1..3) { $z = Measure-Command { Start-Process $exe "--selbsttest `"$t`" `"$PWD\bericht.txt`"" -Wait }; "Startzeit $n`: $([int]$z.TotalMilliseconds) ms" }
$b = Get-Content bericht.txt -Encoding utf8; $b
Ok 'Selbsttest' (($b[0] -like 'done*True*True*True') -and ($b -match 'b.heic'))
$p = Start-Process $exe -PassThru; Start-Sleep 6; $p.Refresh(); Ok 'Fenster oeffnet sich' ((-not $p.HasExited) -and $p.MainWindowTitle -eq 'Foto-Duplikate-Finder') $p.MainWindowTitle
$null = $p.CloseMainWindow(); $null = $p.WaitForExit(8000); Ok 'App beendet sich' $p.HasExited
$daten = "$env:LOCALAPPDATA\FotoDuplikateFinder"; Ok 'Einstellungen gespeichert' (Test-Path "$daten\einstellungen.json")
Ok 'Erneute Installation (Update)' ((Installiere) -eq 0 -and (Test-Path "$daten\einstellungen.json"))
$u = Start-Process "$ziel\unins000.exe" '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART' -Wait -PassThru; Start-Sleep 3
Ok 'Deinstallation' (($u.ExitCode -eq 0) -and -not (Test-Path $exe) -and -not (Test-Path $start) -and -not (Test-Path $desk))
Ok 'Einstellungen bleiben ohne Rueckfrage erhalten' (Test-Path "$daten\einstellungen.json")
"ERGEBNIS: $(if ($script:fehler) { "$script:fehler Fehler" } else { 'alles bestanden' })"; exit [int]($script:fehler -gt 0)
