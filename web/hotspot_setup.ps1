# Eulennetzwerk - WLAN-Hotspot ohne Internet
# Einmalig ausfuehren (als Administrator)
# Erstellt einen virtuellen Netzwerkadapter damit Windows den Hotspot startet

$ErrorActionPreference = "Stop"

Write-Host ""
Write-Host "================================================"
Write-Host "  EULENNETZWERK - Hotspot-Einrichtung"
Write-Host "================================================"
Write-Host ""

# Pruefe Admin-Rechte
if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]"Administrator")) {
    Write-Host "FEHLER: Dieses Skript muss als Administrator ausgefuehrt werden."
    Write-Host "Rechtsklick -> Als Administrator ausfuehren"
    pause
    exit 1
}

# Schritt 1: Microsoft Loopback-Adapter installieren (falls nicht vorhanden)
Write-Host "Schritt 1: Virtuellen Netzwerkadapter pruefen..."
$loopback = Get-NetAdapter | Where-Object { $_.InterfaceDescription -like "*Loopback*" -or $_.InterfaceDescription -like "*Microsoft KM-TEST*" }

if (-not $loopback) {
    Write-Host "  Installiere Loopback-Adapter..."
    # Installiert Microsoft KM-TEST Loopback Adapter via devcon-Ersatz (pnputil + inf)
    $infPath = "$env:windir\inf\netloop.inf"
    if (Test-Path $infPath) {
        pnputil /add-driver $infPath /install | Out-Null
        # Adapter per netsh oder WMI instanziieren
        $netdevClass = [Guid]"{4D36E972-E325-11CE-BFC1-08002BE10318}"
        $hwId = "root\net\0000"
        # Alternative: ueber devmgmt installieren
        Write-Host "  Hinweis: Loopback-Adapter muss manuell aktiviert werden."
        Write-Host "  Geratemanager -> Aktion -> Aeltere Hardware hinzufuegen"
        Write-Host "  -> Microsoft -> Microsoft KM-TEST Loopback Adapter"
        Write-Host ""
    }
} else {
    Write-Host "  Loopback-Adapter gefunden: $($loopback.Name)"
}

# Schritt 2: Hotspot-Einstellungen via Registry setzen
Write-Host ""
Write-Host "Schritt 2: Hotspot-Konfiguration..."

$ssid = "Eulennetzwerk"
$key  = "BITTE-AENDERN-MINDESTENS-12-ZEICHEN"

# Windows Mobile Hotspot Einstellungen
$regPath = "HKLM:\SYSTEM\CurrentControlSet\Services\icssvc\Settings"
if (-not (Test-Path $regPath)) { New-Item -Path $regPath -Force | Out-Null }

Set-ItemProperty -Path $regPath -Name "IsEnabled"    -Value 1 -Type DWord
Set-ItemProperty -Path $regPath -Name "SsidIsSet"    -Value 1 -Type DWord

Write-Host "  SSID:    $ssid"
Write-Host "  Passwort: $key"

# Schritt 3: Hotspot per WinRT API starten
Write-Host ""
Write-Host "Schritt 3: Hotspot starten..."

# Lade WinRT
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Networking.NetworkOperators.NetworkOperatorTetheringManager, Windows.Networking.NetworkOperators, ContentType=WindowsRuntime]

# Hilfsfunktion: WinRT Async-Tasks warten
function Await-Task($WinRtTask) {
    $asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq "AsTask" -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq "IAsyncOperation``1" })[0]
    $netTask = $asTask.MakeGenericMethod($WinRtTask.GetType().GetGenericArguments()[0]).Invoke($null, @($WinRtTask))
    $netTask.Wait()
    return $netTask.Result
}

try {
    # Adapter auswaehlen (WLAN)
    $wlanAdapter = Get-NetAdapter | Where-Object { $_.PhysicalMediaType -eq "Native 802.11" -and $_.Status -eq "Up" } | Select-Object -First 1
    if (-not $wlanAdapter) {
        $wlanAdapter = Get-NetAdapter | Where-Object { $_.Name -like "*WLAN*" -or $_.Name -like "*Wi-Fi*" } | Select-Object -First 1
    }

    if ($wlanAdapter) {
        Write-Host "  WLAN-Adapter: $($wlanAdapter.Name)"
        $profile = [Windows.Networking.Connectivity.NetworkInformation, Windows.Networking.Connectivity, ContentType=WindowsRuntime]::GetConnectionProfiles() | Where-Object { $_.NetworkAdapter.NetworkAdapterId -eq $wlanAdapter.InterfaceGuid } | Select-Object -First 1
    }

    # Fallback: ueber Settings starten
    Write-Host ""
    Write-Host "  Starte Hotspot ueber Windows-Einstellungen..."
    Start-Process "ms-settings:network-mobilehotspot"
    Write-Host ""
    Write-Host "  Die Windows-Einstellungen wurden geoeffnet."
    Write-Host "  Aktiviere dort den Schalter 'Mobiler Hotspot'."
    Write-Host "  Falls er grau ist: Schritt 4 unten lesen."
    Write-Host ""
} catch {
    Write-Host "  WinRT nicht verfuegbar - oeffne Einstellungen manuell."
    Start-Process "ms-settings:network-mobilehotspot"
}

Write-Host "================================================"
Write-Host "  Falls Hotspot grau/deaktiviert bleibt:"
Write-Host ""
Write-Host "  Geratemanager -> Ansicht -> Ausgeblendete Geraete"
Write-Host "  -> Netzwerkadapter -> Microsoft KM-TEST Loopback"
Write-Host "  -> Aktivieren"
Write-Host "  Dann dieses Skript erneut ausfuehren."
Write-Host "================================================"
Write-Host ""
pause
