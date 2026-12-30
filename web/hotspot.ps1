# Eulennetzwerk - WLAN-Hotspot starten (ohne Internet, ohne VPN)
# Funktioniert auf jedem Windows-Geraet mit WLAN-Karte
# Selbst-Elevation: startet automatisch als Administrator

if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole("Administrator")) {
    Start-Process powershell "-ExecutionPolicy Bypass -File `"$PSCommandPath`"" -Verb RunAs
    exit
}

# WLAN-Name und Passwort kommen aus der Konfiguration, NICHT aus diesem Skript.
#
# Bis 14.08.2026 stand hier fest $SSID = "Eulennetzwerk", waehrend
# config/ilija.json "OWLP-Netz" fuehrte - und start.py baut den QR-Code zum
# Verbinden aus GENAU diesem Konfigurationswert. Der Hotspot hiess also
# anders als der QR-Code versprach: Wer ihn scannte, suchte ein Netz, das es
# nicht gab. Und zwar ausgerechnet in dem Moment, in dem jemand Neues
# dazukommen soll.
#
# Dieselbe Familie wie die Fehler vom 13.08.: zwei Quellen fuer dieselbe
# Angabe, nur eine davon gepflegt. Deshalb gibt es jetzt eine Quelle.
# Die Werte unten sind nur der Rueckfall, falls keine Konfiguration
# gefunden wird (etwa im flach entpackten Download-Paket).

$SSID       = "Eulennetzwerk"
$PASSWORT   = "BITTE-AENDERN-MINDESTENS-12-ZEICHEN"
$HOTSPOT_IP = "192.168.137.1"

$kandidaten = @(
    (Join-Path $PSScriptRoot "..\config\ilija.json"),   # voller Stick: Skript liegt in web\
    (Join-Path $PSScriptRoot "config\ilija.json"),      # Skript liegt im Stammverzeichnis
    (Join-Path $PSScriptRoot "..\..\config\ilija.json") # tiefer verschachtelt
)
$cfgDatei = $kandidaten | Where-Object { Test-Path $_ } | Select-Object -First 1

if ($cfgDatei) {
    try {
        $cfg = Get-Content -Path $cfgDatei -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($cfg.wlan_name)     { $SSID       = $cfg.wlan_name }
        if ($cfg.wlan_passwort) { $PASSWORT   = $cfg.wlan_passwort }
        if ($cfg.hotspot_ip)    { $HOTSPOT_IP = $cfg.hotspot_ip }
        Write-Host "  Konfiguration gelesen: $cfgDatei"
    } catch {
        Write-Host "  Konfiguration unlesbar - benutze eingebaute Werte."
    }
} else {
    Write-Host "  Keine config\ilija.json gefunden - benutze eingebaute Werte."
}

Write-Host ""
Write-Host "  EULENNETZWERK - Hotspot wird gestartet..."
Write-Host ""

Add-Type -AssemblyName System.Runtime.WindowsRuntime
[void][Windows.Networking.NetworkOperators.NetworkOperatorTetheringManager, Windows.Networking.NetworkOperators, ContentType=WindowsRuntime]
[void][Windows.Networking.Connectivity.NetworkInformation, Windows.Networking.Connectivity, ContentType=WindowsRuntime]

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]

function Await($Task, $Type) {
    try {
        $net = $asTaskGeneric.MakeGenericMethod($Type).Invoke($null, @($Task))
        $net.Wait(-1) | Out-Null
        return $net.Result
    } catch { }
}

# Quelle suchen: Ethernet (kein Internet noetig) -> Bluetooth -> aktives Internet
# Reihenfolge: universell verfuegbar zuerst
$reihenfolge = @("Ethernet", "Bluetooth-Netzwerkverbindung")
$quelle = $null

$profile = [Windows.Networking.Connectivity.NetworkInformation]::GetConnectionProfiles()

foreach ($name in $reihenfolge) {
    $p = $profile | Where-Object { $_.ProfileName -eq $name } | Select-Object -First 1
    if ($p) {
        $cap = [Windows.Networking.NetworkOperators.NetworkOperatorTetheringManager]::GetTetheringCapabilityFromConnectionProfile($p)
        if ($cap -eq "Enabled") {
            $quelle = $p
            break
        }
    }
}

# Letzter Fallback: aktive Internetverbindung
if (-not $quelle) {
    $quelle = [Windows.Networking.Connectivity.NetworkInformation]::GetInternetConnectionProfile()
}

if (-not $quelle) {
    Write-Host "  FEHLER: Kein nutzbarer Netzwerkadapter gefunden."
    Write-Host "  Bitte sicherstellen dass ein Ethernet- oder Bluetooth-Adapter vorhanden ist."
    Write-Host ""
    pause
    exit 1
}

Write-Host "  Quelle: $($quelle.ProfileName)"

$mgr = [Windows.Networking.NetworkOperators.NetworkOperatorTetheringManager]::CreateFromConnectionProfile($quelle)

# SSID + Passwort setzen
$cfg = New-Object Windows.Networking.NetworkOperators.NetworkOperatorTetheringAccessPointConfiguration
$cfg.Ssid       = $SSID
$cfg.Passphrase = $PASSWORT

try {
    Await ($mgr.ConfigureAccessPointAsync($cfg)) ([Windows.Networking.NetworkOperators.NetworkOperatorTetheringOperationResult]) | Out-Null
} catch { }

Start-Sleep -Milliseconds 500

# Hotspot starten
if ($mgr.TetheringOperationalState -ne "On") {
    try {
        Await ($mgr.StartTetheringAsync()) ([Windows.Networking.NetworkOperators.NetworkOperatorTetheringOperationResult]) | Out-Null
    } catch { }
}

Start-Sleep -Milliseconds 800

$status = $mgr.TetheringOperationalState
$aktuell = $mgr.GetCurrentAccessPointConfiguration()

Write-Host ""
if ($status -eq "On") {
    Write-Host "  Hotspot laeuft!"
    Write-Host ""
    Write-Host "  WLAN-Name:  $($aktuell.Ssid)"
    Write-Host "  Passwort:   $($aktuell.Passphrase)"
    Write-Host ""
    Write-Host "  Andere Geraete verbinden sich mit diesem WLAN."
    Write-Host "  Dann im Browser:  http://$HOTSPOT_IP/welcome.html"
    Write-Host "  (Falls Port 80 belegt war: http://${HOTSPOT_IP}:8088/welcome.html)"
    Write-Host ""
    Write-Host "  Fenster offen lassen - schliesst automatisch nach 60 Sek."
    Start-Sleep -Seconds 60
} else {
    Write-Host "  Status: $status"
    Write-Host ""
    Write-Host "  Falls der Hotspot nicht startet:"
    Write-Host "  Einstellungen -> Netzwerk -> Mobiler Hotspot -> Einschalten"
    Write-Host ""
    pause
}
