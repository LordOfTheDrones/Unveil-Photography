# The setup window of Unveil for Windows. Install_Unveil.bat opens it.
#
# It uses only what every Windows 10 and 11 has (PowerShell 5.1 and WPF), because Python may not be here
# yet. It finds or installs Python, asks what to install, and lets install_unveil.py do that; what that
# prints as "@@{...}" moves the steps and the bar, the rest goes under Details and in last_setup.txt.
#
#   -Open    see that the window can be built, then open it without a console (exit code 1: it can't)
#   -Check   only see that it can be built
#   -Load    only define the functions (for tests)
#
# Keep this file plain ASCII: PowerShell 5.1 reads anything else wrongly.
param([switch]$Open, [switch]$Check, [switch]$Load)
$ErrorActionPreference = 'Stop'
$script:here = Split-Path -Parent $PSScriptRoot
$script:engine = Join-Path $PSScriptRoot 'install_unveil.py'
$script:logFile = Join-Path $PSScriptRoot 'last_setup.txt'
$script:names = 'Icon', 'Title', 'Sub', 'Details', 'Go', 'Quit', 'ChoicePage', 'PythonText', 'PythonWhy', 'LibrariesText',
    'LibrariesWhy', 'Extras', 'Python313', 'Python313Why', 'Ffmpeg', 'FfmpegWhy', 'Darktable', 'DarktableWhy', 'Gimp',
    'GimpWhy', 'Desktop', 'Old', 'WorkPage', 'Result', 'Bar', 'Doing', 'Steps', 'Log'
$script:marks = @{ wait = [string][char]0x25CB; now = [string][char]0x25CF; done = [string][char]0x2713; note = '!'; fail = [string][char]0x2715 }
$script:share = @{ python = 15; libraries = 60; ffmpeg = 10; darktable = 10; gimp = 12; shortcuts = 3; check = 5 }
$script:job = $null; $script:steps = @(); $script:python = ''; $script:page = 'look'; $script:goes = ''; $script:failed = ''

# --------------------------------------------------------------- the window
function New-SetupWindow {
    Add-Type -AssemblyName PresentationFramework, PresentationCore, WindowsBase
    $script:window = [Windows.Markup.XamlReader]::Parse([IO.File]::ReadAllText((Join-Path $PSScriptRoot 'window.xaml')))
    $script:ui = @{}
    foreach ($n in $script:names) {
        $script:ui[$n] = $script:window.FindName($n)
        if ($null -eq $script:ui[$n]) { throw "window.xaml has no $n" }
    }
    $png = Join-Path $script:here 'icon.png'
    if (Test-Path -LiteralPath $png) {
        $image = [Windows.Media.Imaging.BitmapFrame]::Create([Uri]$png, 'None', 'OnLoad')
        $script:window.Icon = $image
        $script:ui.Icon.Source = $image
    }
    $script:ui.Go.Add_Click({ Invoke-Safely { Push-Go } })
    $script:ui.Quit.Add_Click({ $script:window.Close() })
    $script:ui.Details.Add_Click({ Set-Details ($script:ui.Log.Visibility -ne 'Visible') })
    $script:window.Add_Closing({ param($from, $e) if (-not (Stop-Setup)) { $e.Cancel = $true } })
    $script:timer = New-Object Windows.Threading.DispatcherTimer
    $script:timer.Interval = [TimeSpan]::FromMilliseconds(80)
    $script:timer.Add_Tick({ Invoke-Safely { Step-Job; Step-Bar } })
    $script:window.Add_Loaded({
        $script:window.Topmost = $true              # (Windows may open it behind the folder it was started from)
        [void]$script:window.Activate()
        $script:window.Topmost = $false
        $script:timer.Start()
        Invoke-Safely { Start-Look }
    })
}

function Invoke-Safely([scriptblock]$what) {
    try { & $what } catch {
        Add-Log ("$_`n" + $_.ScriptStackTrace)
        Show-Failed "Something went wrong in setup itself: $($_.Exception.Message)"
    }
}

# So that the taskbar shows Unveil's icon and not PowerShell's. Only looks: it may fail.
function Set-TaskbarIcon {
    try {
        $t = Add-Type -PassThru -Namespace Unveil -Name Shell -MemberDefinition ('[DllImport("shell32.dll")] public static extern ' +
            'int SetCurrentProcessExplicitAppUserModelID([MarshalAs(UnmanagedType.LPWStr)] string id);')
        [void]$t::SetCurrentProcessExplicitAppUserModelID('Unveil.Setup')
    } catch { }
}

function Confirm-Stop {
    $a = [Windows.MessageBox]::Show($script:window, "Setup isn't finished yet. Stop it?`n`nYou can run it again at any time.",
        'Unveil setup', 'YesNo', 'Question', 'No')
    return $a -eq 'Yes'
}

function Get-UnveilVersion {
    $m = Select-String -LiteralPath (Join-Path $script:here 'unveil\core.py') -Pattern '^VERSION = "([^"]+)"' | Select-Object -First 1
    if ($m) { return $m.Matches[0].Groups[1].Value }
    return ''
}

function Add-Log([string]$line) {
    $script:ui.Log.AppendText($line + "`r`n")
    $script:ui.Log.ScrollToEnd()
    try { [IO.File]::AppendAllText($script:logFile, $line + "`r`n") } catch { }
}

function Set-Details([bool]$show) {
    $script:ui.Log.Visibility = $(if ($show) { 'Visible' } else { 'Collapsed' })
    $script:ui.Details.Content = $(if ($show) { 'Hide details' } else { 'Show details' })
    if ($show) { $script:window.UpdateLayout(); $script:ui.Log.ScrollToEnd() }
}

# ---------------------------------------------------- programs in the background
function Join-Arguments([string[]]$list) {
    return (($list | ForEach-Object { if ($_ -match '[\s]' -or $_ -eq '') { '"' + $_ + '"' } else { $_ } }) -join ' ')
}

# Starts a program without a window. $onLine gets each line it prints, $onEnd its exit code (-1: it didn't
# start or took longer than $limit seconds). One at a time; Step-Job, from the timer, follows it.
function Start-Job1([string]$file, [string[]]$list, [scriptblock]$onLine, [scriptblock]$onEnd, [int]$limit = 0) {
    $i = New-Object Diagnostics.ProcessStartInfo
    $i.FileName = $file
    $i.Arguments = Join-Arguments $list
    $i.WorkingDirectory = $script:here
    $i.UseShellExecute = $false
    $i.CreateNoWindow = $true
    $i.RedirectStandardOutput = $true
    $i.RedirectStandardInput = $true
    $i.StandardOutputEncoding = [Text.Encoding]::UTF8
    $i.EnvironmentVariables['PYTHONIOENCODING'] = 'utf-8'
    $i.EnvironmentVariables.Remove('PYTHONHOME')
    $i.EnvironmentVariables.Remove('PYTHONPATH')
    $i.EnvironmentVariables.Remove('UNVEIL_PYTHON_CHOSEN')
    try {
        $p = [Diagnostics.Process]::Start($i)
        $p.StandardInput.Close()
    } catch {
        & $onEnd -1
        return
    }
    $script:job = @{ proc = $p; read = $p.StandardOutput.ReadLineAsync(); onLine = $onLine; onEnd = $onEnd
                     heard = Get-Date; began = Get-Date; limit = $limit }
}

function Step-Job {
    $j = $script:job
    if ($null -eq $j) { return }
    for ($n = 0; $n -lt 200 -and $j.read -and $j.read.IsCompleted; $n++) {
        $line = $j.read.Result
        if ($null -eq $line) { $j.read = $null; break }
        $j.heard = Get-Date
        $j.read = $j.proc.StandardOutput.ReadLineAsync()
        & $j.onLine $line
    }
    if ($j.limit -and ((Get-Date) - $j.began).TotalSeconds -gt $j.limit) {
        $script:job = $null
        Stop-Tree $j.proc
        & $j.onEnd -1
    } elseif ($j.proc.HasExited -and ($null -eq $j.read -or ((Get-Date) - $j.heard).TotalSeconds -gt 3)) {
        $script:job = $null                        # (a program it left running may still hold the output)
        & $j.onEnd $j.proc.ExitCode
    }
}

function Stop-Tree($p) {
    if ($p.HasExited) { return }
    try { & taskkill.exe /T /F /PID $p.Id 2>&1 | Out-Null } catch { }
    try { if (-not $p.HasExited) { $p.Kill() } } catch { }
}

# True if the window may close. Asks first while something is being installed.
function Stop-Setup {
    if ($script:page -eq 'work' -and -not (Confirm-Stop)) { return $false }
    $j = $script:job
    $script:job = $null
    $script:page = 'closed'
    if ($j) { Stop-Tree $j.proc }
    return $true
}

# ----------------------------------------------------------------- Python
$script:isPython = 'import sys; print(sys.executable); sys.exit(0 if sys.version_info >= (3, 10) else 1)'

# Looks for a Python that is new enough, one candidate after the other; then runs $found, or $none.
function Find-Python([scriptblock]$found, [scriptblock]$none) {
    $script:candidates = New-Object Collections.Queue
    $last = Join-Path $PSScriptRoot 'python_path.txt'            # the one Unveil runs in now, if any
    if (Test-Path -LiteralPath $last) { $script:candidates.Enqueue(@(@(Get-Content -LiteralPath $last -Encoding UTF8)[0])) }
    $script:candidates.Enqueue(@('py', '-3'))
    $script:candidates.Enqueue(@('python'))
    if ($env:LOCALAPPDATA) {
        $dir = Join-Path $env:LOCALAPPDATA 'Programs\Python'
        Get-ChildItem -Path $dir -Filter 'Python3*' -Directory -ErrorAction SilentlyContinue | Sort-Object Name -Descending |
            ForEach-Object { $script:candidates.Enqueue(@((Join-Path $_.FullName 'python.exe'))) }
    }
    $script:onFound = $found; $script:onNone = $none
    Test-NextPython
}

function Test-NextPython {
    if ($script:candidates.Count -eq 0) { & $script:onNone; return }
    $c = @($script:candidates.Dequeue())
    $script:said = ''
    $rest = @($c | Select-Object -Skip 1) + @('-c', $script:isPython)
    Start-Job1 $c[0] $rest { param($line) if ($line) { $script:said = $line } } {
        param($code)
        if ($code -eq 0 -and $script:said) { $script:python = $script:said; & $script:onFound } else { Test-NextPython }
    } 20
}

# Files of an Unveil before 1.25, left when this one was unpacked over it: see leftovers() in install_unveil.py.
$script:oldBats = @{ 'Install.bat' = 'title Unveil setup'; 'Run_tests.bat' = 'Running the Unveil self-test'
    'Run_Unveil_debug.bat' = 'Starts Unveil with its console output'; 'Light_probe.bat' = 'Light check: reads' }

function Test-Leftovers {
    foreach ($f in Get-ChildItem -Path (Join-Path $script:here 'engine') -Filter 'ir_*.py' -ErrorAction SilentlyContinue) {
        if (Test-Path -LiteralPath (Join-Path $script:here $f.Name)) { return $true }
    }
    foreach ($n in $script:oldBats.Keys) {
        $f = Join-Path $script:here $n
        if ((Test-Path -LiteralPath $f) -and (Select-String -LiteralPath $f -SimpleMatch $script:oldBats[$n] -Quiet)) { return $true }
    }
    return $false
}

function Get-Winget { return [bool](Get-Command winget.exe -CommandType Application -ErrorAction SilentlyContinue) }

# ------------------------------------------------------------ 1. the choices
function Start-Look {
    $script:page = 'look'
    $v = Get-UnveilVersion
    $script:ui.Sub.Text = $(if ($v) { "Version $v" } else { '' })
    $script:ui.Go.IsEnabled = $false
    $script:facts = $null
    Find-Python {
        Start-Job1 $script:python @('-u', $script:engine, '--look') {
            param($line) if ($line.StartsWith('@@')) { $script:facts = $line.Substring(2) | ConvertFrom-Json }
        } { param($code) Show-Choices } 60
    } { Show-Choices }
}

function Show-Choices {
    $script:page = 'choices'
    $u = $script:ui; $f = $script:facts
    $winget = Get-Winget
    $script:goes = 'install'
    $u.Go.Content = $(if ($f -and $f.again) { 'Update' } else { 'Install' })
    $u.Go.IsEnabled = $true
    $u.Extras.IsEnabled = $true
    if ($script:python) {
        $u.PythonText.Text = $(if ($f) { "Python $($f.python)" } else { 'Python' })
        $u.PythonWhy.Text = 'Already on this computer.'
    } elseif ($winget) {
        $u.PythonText.Text = 'Python 3.13'
        $u.PythonWhy.Text = 'Will be installed, for your Windows account only. Unveil runs in it.'
    } else {
        $u.PythonText.Text = "Python 3.13 isn't here, and setup can't install it on this computer"
        $u.PythonWhy.Text = 'Download it from python.org and install it, with "Add python.exe to PATH" ticked. Then click Look again.'
        $u.Extras.IsEnabled = $false
        $u.Go.Content = 'Open python.org'
        $script:goes = 'python.org'
    }
    if ($f -and -not $f.ai) {
        if ($f.other -or $winget) {
            $u.Python313.Visibility = 'Visible'
            $u.Python313.IsChecked = $true
            $u.Python313Why.Text = "Smart masks and AI noise reduction don't work with Python $($f.python) yet. Everything else does. " +
                "Python $($f.python) stays as it is."
        } else {
            $u.PythonWhy.Text = "Already on this computer. Two optional AI features, smart masks and AI noise reduction, don't work " +
                'with it yet. For those, install Python 3.13 from python.org and run setup again.'
        }
    }
    foreach ($n in 'Ffmpeg', 'Darktable', 'Gimp') {
        if ($f -and $f.($n.ToLower())) {
            $u[$n].IsChecked = $true
            $u[$n].IsEnabled = $false
            $u[$n + 'Why'].Text = 'Already on this computer.'
        } elseif (-not $winget) {
            $u[$n].IsChecked = $false
            $u[$n].IsEnabled = $false
            $u[$n + 'Why'].Text = "Setup can't install it on this computer: Windows' App Installer is missing. You can install it yourself."
        }
    }
    if (Test-Leftovers) { $u.Old.Visibility = 'Visible' }
}

function Push-Go {
    switch ($script:goes) {
        'install' { Start-Work }
        'python.org' {
            Start-Process 'https://www.python.org/downloads/windows/'
            $script:ui.Go.Content = 'Look again'
            $script:goes = 'look'
        }
        'look' { Start-Look }
        'again' { Start-Work }
        'start' { Start-Unveil }
    }
}

# --------------------------------------------------------------- 2. the work
function Get-Ticked {
    $u = $script:ui
    $out = @()
    if ($u.Python313.Visibility -eq 'Visible' -and $u.Python313.IsChecked) { $out += 'python313' }
    foreach ($n in 'Ffmpeg', 'Darktable', 'Gimp') { if ($u[$n].IsChecked -and $u[$n].IsEnabled) { $out += $n.ToLower() } }
    if ($u.Desktop.IsChecked) { $out += 'desktop' }
    if ($u.Old.Visibility -eq 'Visible' -and $u.Old.IsChecked) { $out += 'old' }
    return $out
}

function Start-Work {
    $u = $script:ui
    $script:page = 'work'; $script:failed = ''; $script:goes = ''
    if (-not $script:steps) { $script:ticked = @(Get-Ticked) }          # (Try again keeps what was ticked)
    $list = @()
    if (-not $script:python -or $script:ticked -contains 'python313') { $list += , @('python', 'Python 3.13') }
    $list += , @('libraries', "Unveil's libraries")
    if ($script:ticked -contains 'ffmpeg') { $list += , @('ffmpeg', 'ffmpeg') }
    if ($script:ticked -contains 'darktable') { $list += , @('darktable', 'Darktable') }
    if ($script:ticked -contains 'gimp') { $list += , @('gimp', 'GIMP') }
    $list += , @('shortcuts', 'Shortcuts')
    $list += , @('check', 'Check that Unveil starts')
    $script:steps = @($list | ForEach-Object {
        [pscustomobject]@{ id = $_[0]; name = $_[1]; state = 'wait'; mark = $script:marks.wait; note = ''; at = 0.0; measured = $false; began = $null }
    })
    $u.Steps.ItemsSource = $script:steps
    $u.ChoicePage.Visibility = 'Collapsed'
    $u.WorkPage.Visibility = 'Visible'
    $u.Result.Visibility = 'Collapsed'
    $u.Bar.Visibility = 'Visible'; $u.Bar.Value = 0
    $u.Doing.Visibility = 'Visible'; $u.Doing.Text = ''
    $u.Details.Visibility = 'Visible'
    $u.Title.Text = 'Setting up Unveil'
    $u.Go.Visibility = 'Collapsed'
    $u.Quit.Content = 'Cancel'
    $u.Log.Clear()
    try { [IO.File]::WriteAllText($script:logFile, '') } catch { }
    Add-Log "Unveil $(Get-UnveilVersion) setup, $(Get-Date -Format 'yyyy-MM-dd HH:mm')"
    if ($script:python) { Start-Engine } else { Install-Python }
}

function Install-Python {
    Set-Step 'python' 'now' 'Downloading and installing it. This can take a few minutes'
    Start-Job1 'winget' @('install', '-e', '--id', 'Python.Python.3.13', '--source', 'winget', '--scope', 'user', '--silent',
        '--accept-package-agreements', '--accept-source-agreements') {
        param($line) if ($line -match '\w\w' -and $line -notmatch '[\u2580-\u259F]') { Add-Log $line.Trim() }
    } {
        param($code)
        Find-Python { Set-Step 'python' 'done'; Start-Engine } {
            Set-Step 'python' 'fail'
            Show-Failed ("Python 3.13 couldn't be installed. Check the internet connection, then try again. " +
                "You can also install it yourself from python.org and run setup again.")
        }
    }
}

function Start-Engine {
    Start-Job1 $script:python (@('-u', $script:engine, '--window') + $script:ticked) { param($line) Read-Line $line } {
        param($code)
        if ($code -eq 0 -and -not $script:failed) { Show-Ready } else {
            Show-Failed $(if ($script:failed) { $script:failed } else { 'Setup stopped before it was finished. Details says how far it came.' })
        }
    }
}

function Read-Line([string]$line) {
    if (-not $line.StartsWith('@@')) { Add-Log $line; return }
    $m = $line.Substring(2) | ConvertFrom-Json
    if ($m.state -eq 'fail') { $script:failed = $m.text }
    Set-Step $m.step $m.state $m.text $m.at
}

function Set-Step([string]$id, [string]$state, [string]$text = '', $at = $null) {
    $s = $script:steps | Where-Object { $_.id -eq $id } | Select-Object -First 1
    if (-not $s) { return }
    $was = $s.state
    if ($state -eq 'now') {
        if ($was -ne 'now') { $s.began = Get-Date }
        if ($null -ne $at) { $s.measured = $true; $s.at = [Math]::Max($s.at, [double]$at) }
        $script:ui.Doing.Text = $(if ($text) { "$text..." } else { '' })
    } else {
        $s.at = 1.0
        $script:ui.Doing.Text = ''
        if ($state -eq 'note') { $s.note = $text }
    }
    $s.state = $state
    $s.mark = $script:marks[$state]
    if ($was -ne $state) { $script:ui.Steps.Items.Refresh() }
    Step-Bar
}

# The bar never stands still for long: a step that can't say how far it is creeps on, ever slower.
function Step-Bar {
    if ($script:page -ne 'work') { return }
    $sum = 0.0; $done = 0.0
    foreach ($s in $script:steps) {
        if ($s.state -eq 'now' -and $s.began) {
            $creep = 0.9 * (1 - [Math]::Exp(-((Get-Date) - $s.began).TotalSeconds / 90))
            if (-not $s.measured) { $s.at = [Math]::Max($s.at, $creep) }
        }
        $w = $script:share[$s.id]
        $sum += $w; $done += $w * $s.at
    }
    if ($sum) { $script:ui.Bar.Value = [Math]::Max($script:ui.Bar.Value, 1000 * $done / $sum) }
}

# ---------------------------------------------------------------- 3. the end
function Show-End([string]$title, [string]$text) {
    $u = $script:ui
    $u.ChoicePage.Visibility = 'Collapsed'
    $u.WorkPage.Visibility = 'Visible'
    $u.Bar.Visibility = 'Collapsed'
    $u.Doing.Visibility = 'Collapsed'
    $u.Title.Text = $title
    $u.Result.Text = $text
    $u.Result.Visibility = 'Visible'
    $u.Details.Visibility = 'Visible'
    $u.Quit.Content = 'Close'
    $u.Go.Visibility = 'Visible'
    $u.Go.IsEnabled = $true
}

function Show-Ready {
    $script:page = 'end'; $script:goes = 'start'
    $where = $(if ($script:ticked -contains 'desktop') { 'on the desktop and in the Start menu' } else { 'in the Start menu' })
    Show-End 'Unveil is ready' ("Unveil is $where. Keep this folder: Unveil runs from it.`n`n" +
        'The AI features are optional. Unveil asks before it downloads anything for them.')
    $script:ui.Go.Content = 'Start Unveil'
}

function Show-Failed([string]$text) {
    $script:page = 'end'; $script:goes = 'again'
    $j = $script:job
    $script:job = $null
    if ($j) { Stop-Tree $j.proc }
    foreach ($s in $script:steps) { if ($s.state -eq 'now') { $s.state = 'fail'; $s.mark = $script:marks.fail } }
    $script:ui.Steps.Items.Refresh()
    Show-End "Setup didn't finish" "$text`n`nIt is safe to run setup again. Your photos and settings weren't touched."
    $script:ui.Go.Content = 'Try again'
}

function Start-Unveil {
    $file = Join-Path $PSScriptRoot 'python_path.txt'
    $python = @(Get-Content -LiteralPath $file -Encoding UTF8)[1]
    Start-Process -FilePath $python -ArgumentList ('"' + (Join-Path $script:here 'Unveil.pyw') + '"') -WorkingDirectory $script:here
    $script:window.Close()
}

# ------------------------------------------------------------------- start
if ($Load) { return }
if ($Open -or $Check) {
    try {
        New-SetupWindow
        if ($Open) {
            $i = New-Object Diagnostics.ProcessStartInfo
            $i.FileName = (Get-Process -Id $PID).Path
            $i.Arguments = '-NoProfile -Sta -ExecutionPolicy Bypass -File "' + $PSCommandPath + '"'
            $i.WorkingDirectory = $script:here
            $i.UseShellExecute = $false
            $i.CreateNoWindow = $true
            [void][Diagnostics.Process]::Start($i)
        }
        exit 0
    } catch {
        Write-Host "$_"
        exit 1
    }
}
try {
    Set-TaskbarIcon
    New-SetupWindow
    $first = $false
    $script:alone = New-Object Threading.Mutex($true, 'UnveilSetup', [ref]$first)
    if (-not $first) {
        [void][Windows.MessageBox]::Show('Unveil setup is already open.', 'Unveil setup', 'OK', 'Information')
        exit 0
    }
    [void]$script:window.ShowDialog()
} catch {
    Add-Type -AssemblyName System.Windows.Forms
    [void][Windows.Forms.MessageBox]::Show("The setup window stopped: $_`n`nTo set up Unveil without it, open a command prompt in " +
        "Unveil's folder and type:`n`nInstall_Unveil.bat /text", 'Unveil setup')
    exit 1
}
