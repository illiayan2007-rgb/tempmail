$ws = New-Object -ComObject WScript.Shell
$desk = [Environment]::GetFolderPath('Desktop')
$path = Join-Path $desk 'TempMail.lnk'
$lnk = $ws.CreateShortcut($path)
$lnk.TargetPath = Join-Path $PSScriptRoot 'TempMail.exe'
$lnk.WorkingDirectory = $PSScriptRoot
$lnk.IconLocation = Join-Path $PSScriptRoot 'ui\icon.ico'
$lnk.Description = 'TempMail - vremennye adresa'
$lnk.Save()
$chk = $ws.CreateShortcut($path)
Write-Output ("path: " + $chk.FullName)
Write-Output ("target: " + $chk.TargetPath)
Write-Output ("icon: " + $chk.IconLocation)
Write-Output ("exists: " + (Test-Path $path))
