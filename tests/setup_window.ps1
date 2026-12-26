# Drives the real setup window on Windows and saves pictures of it: setup_window.ps1 FOLDER [-Bat]
# It really installs Unveil's libraries, ffmpeg and the shortcuts, so run it on a computer kept for tests
# (.github/workflows/windows-setup.yml does). -Bat: open it with Install_Unveil.bat instead, and only look.
param([Parameter(Mandatory)][string]$Folder, [switch]$Bat)
$ErrorActionPreference = 'Stop'
$unveil = Split-Path -Parent $PSScriptRoot
[void](New-Item -ItemType Directory -Force $Folder)
Add-Type -AssemblyName System.Drawing, System.Windows.Forms

if ($Bat) {
    $before = @(Get-Process powershell | ForEach-Object Id)
    $p = Start-Process -FilePath (Join-Path $unveil 'Install_Unveil.bat') -PassThru
    $end = (Get-Date).AddSeconds(60)
    do {
        Start-Sleep -Milliseconds 500
        $w = Get-Process powershell | Where-Object { $before -notcontains $_.Id -and $_.MainWindowTitle -eq 'Unveil setup' -and $p.HasExited }
    } until ($w -or (Get-Date) -gt $end)
    if (-not $w) { throw 'the window did not open' }
    Start-Sleep 8
    $b = [Windows.Forms.Screen]::PrimaryScreen.Bounds
    $pic = New-Object Drawing.Bitmap $b.Width, $b.Height
    [Drawing.Graphics]::FromImage($pic).CopyFromScreen(0, 0, 0, 0, $pic.Size)
    $pic.Save((Join-Path $Folder 'screen.png'))
    if (-not $w.CloseMainWindow() -or -not $w.WaitForExit(10000)) { throw 'the window did not close' }
    'opened by Install_Unveil.bat, and closed'
    return
}

. (Join-Path $unveil 'setup\installer.ps1') -Load
Set-Content (Join-Path $unveil 'Install.bat') "@echo off`r`ntitle Unveil setup"      # as left by an older Unveil
Set-Content (Join-Path $unveil 'ir_color.py') 'raise SystemExit("an old script was used")'
Set-Content (Join-Path $unveil 'ir_mine.py') '# not one of Unveil'
New-SetupWindow
function Confirm-Stop { return $true }
function Save-Picture([string]$name) {
    $script:window.UpdateLayout()
    $c = $script:window.Content
    $r = New-Object Windows.Media.Imaging.RenderTargetBitmap ([int]($c.ActualWidth * 2)), ([int]($c.ActualHeight * 2)), 192, 192, ([Windows.Media.PixelFormats]::Pbgra32)
    $back = New-Object Windows.Media.DrawingVisual
    $d = $back.RenderOpen()
    $d.DrawRectangle($script:window.Background, $null, (New-Object Windows.Rect 0, 0, $c.ActualWidth, $c.ActualHeight))
    $d.Close()
    $r.Render($back); $r.Render($c)
    $e = New-Object Windows.Media.Imaging.PngBitmapEncoder
    $e.Frames.Add([Windows.Media.Imaging.BitmapFrame]::Create($r))
    $f = [IO.File]::Create((Join-Path $Folder "$name.png"))
    $e.Save($f); $f.Close()
}
$script:shot = 0; $script:lastBar = 0.0; $script:from = Get-Date; $script:problem = ''
$driver = New-Object Windows.Threading.DispatcherTimer
$driver.Interval = [TimeSpan]::FromMilliseconds(400)
$driver.Add_Tick({
    try {
        if ($script:ui.Bar.Value -lt $script:lastBar) { throw 'the bar went back' }
        $script:lastBar = $script:ui.Bar.Value
        if (((Get-Date) - $script:from).TotalMinutes -gt 12) { throw "too slow, at: $($script:page)" }
        if ($script:shot -eq 0 -and $script:page -eq 'choices') {
            Save-Picture '1-choices'
            $script:shot = 1
            Push-Go
        } elseif ($script:shot -eq 1 -and $script:page -eq 'work' -and $script:ui.Doing.Text -match 'MB') {
            Save-Picture '2-installing'
            $script:shot = 2
        } elseif ($script:page -eq 'end') {
            Save-Picture '3-end'
            Set-Details $true
            Save-Picture '4-details'
            $script:result = $script:ui.Title.Text
            $script:steps | ForEach-Object { "$($_.id): $($_.state) $($_.note)" } | Out-Host
            Show-Failed "The libraries couldn't be downloaded. Check the internet connection, then try again."
            Save-Picture '5-failed'
            $driver.Stop(); $script:window.Close()
        }
    } catch { $script:problem = "$_"; $driver.Stop(); $script:page = 'end'; $script:window.Close() }
})
$driver.Start()
[void]$script:window.ShowDialog()
Get-Content $script:logFile | Out-Host
if ($script:problem) { throw $script:problem }
if ($script:result -ne 'Unveil is ready') { throw "ended with: $($script:result)" }
foreach ($n in 'Install.bat', 'ir_color.py') { if (Test-Path (Join-Path $unveil $n)) { throw "the old $n is still there" } }
if (-not (Test-Path (Join-Path $unveil 'ir_mine.py'))) { throw "a file that isn't Unveil's was removed" }
$lnk = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Unveil.lnk'
if (-not (Test-Path $lnk)) { throw 'no shortcut on the desktop' }
"ready in $([int]((Get-Date) - $script:from).TotalSeconds) s"
