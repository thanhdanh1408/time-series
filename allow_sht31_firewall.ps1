# Run once in PowerShell as Administrator, on your trusted Private Wi-Fi network.
$ErrorActionPreference = 'Stop'
$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Open PowerShell as Administrator and run this script again. It only allows TCP 18884 on Private Wi-Fi from LocalSubnet.'
}
$ruleName = 'DATN-SHT31-MQTT-18884-Private-WiFi'
if (Get-NetFirewallRule -Name $ruleName -ErrorAction SilentlyContinue) {
    Write-Host 'SHT31 firewall rule already exists.'
} else {
    New-NetFirewallRule -Name $ruleName -DisplayName 'DATN SHT31 MQTT 18884 (Private Wi-Fi, LocalSubnet)' -Direction Inbound -Action Allow -Protocol TCP -LocalPort 18884 -Profile Private -InterfaceAlias 'Wi-Fi' -RemoteAddress LocalSubnet | Out-Null
    Write-Host 'Allowed MQTT TCP 18884 on Private Wi-Fi for LocalSubnet.'
}
