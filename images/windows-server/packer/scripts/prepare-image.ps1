$ErrorActionPreference = 'Stop'

$windowsVersion = $env:LABCONTAINERS_WINDOWS_VERSION
$virtioOs = $env:LABCONTAINERS_VIRTIO_OS
if ($windowsVersion -notmatch '^[0-9]{4}$' -or $virtioOs -notmatch '^2k[0-9]{2}$') {
  throw 'LABCONTAINERS_WINDOWS_VERSION and LABCONTAINERS_VIRTIO_OS are required'
}

# Install this release's signed virtio drivers before the image is detached
# from Packer's emulated IDE/e1000 hardware.
$virtio = Get-Volume -FileSystemLabel LABCONTAINERS -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $virtio) { throw 'Packer auxiliary ISO is not attached' }
$virtioRoot = "$($virtio.DriveLetter):\"
$driverRoots = @('NetKVM', 'vioserial', 'viostor', 'vioscsi', 'Balloon')
foreach ($driver in $driverRoots) {
  $path = Join-Path $virtioRoot "$driver\$virtioOs\amd64"
  if (-not (Test-Path $path)) { throw "virtio-win has no $driver driver for $virtioOs" }
  pnputil.exe /add-driver "$path\*.inf" /subdirs /install | Out-Null
}

$qga = Get-ChildItem -Path $virtioRoot -Filter 'qemu-ga-x86_64.msi' -Recurse | Select-Object -First 1
if (-not $qga) { throw 'qemu-ga-x86_64.msi is missing from virtio-win ISO' }
$qgaProcess = Start-Process msiexec.exe -ArgumentList @('/i', $qga.FullName, '/qn', '/norestart') -Wait -PassThru
if ($qgaProcess.ExitCode -notin @(0, 3010)) { throw "QEMU Guest Agent install failed: $($qgaProcess.ExitCode)" }
$qgaExecutable = Join-Path $env:ProgramFiles 'qemu-ga\qemu-ga.exe'
if (-not (Get-Service qemu-ga -ErrorAction SilentlyContinue)) {
  & $qgaExecutable -s install
}
Set-Service qemu-ga -StartupType Automatic
Start-Service qemu-ga

Set-ItemProperty -Path 'HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem' -Name LongPathsEnabled -Value 1 -Type DWord

$sysprepAnswer = Join-Path $virtioRoot 'sysprep-unattend.xml'
if (-not (Test-Path $sysprepAnswer)) { throw 'Sysprep answer file is missing from the Packer auxiliary ISO' }
New-Item -ItemType Directory -Force C:\Labcontainers | Out-Null
Copy-Item -Force $sysprepAnswer C:\Labcontainers\sysprep-unattend.xml
$current = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion'
$osBuild = "$($current.CurrentBuild).$($current.UBR)"
Set-Content C:\Labcontainers\image.json ('{"schema":1,"os":"windows-server-' + $windowsVersion + '","build":"' + $osBuild + '","virtio":"' + $virtioOs + '","qga":true,"generalized":true}') -Encoding Ascii
# The image builder reads this line from the Packer log to tag the image.
Write-Output "LABCONTAINERS_OS_BUILD=$osBuild"
