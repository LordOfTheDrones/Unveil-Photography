# Draws Unveil's setup window with changed wording, for the wording editor: setup_preview.ps1 SETUP OUT
# SETUP is a copy of the setup folder. Nothing is installed: the functions that would are replaced.
# Writes pictures and pages.json (what is where) to OUT.
param([Parameter(Mandatory)][string]$Setup, [Parameter(Mandatory)][string]$Out)
$ErrorActionPreference = 'Stop'
. (Join-Path $Setup 'installer.ps1') -Load
$script:logFile = Join-Path $Out 'setup.txt'
function Start-Look { }
function Start-Engine { }
function Install-Python { }
function Get-Winget { return $script:winget }
function Test-Leftovers { return $true }
$script:pages = @()

function Get-Texts($node, $top) {
    if ($node -is [Windows.UIElement] -and $node.Visibility -ne 'Visible') { return }
    if ($node -is [Windows.Controls.TextBlock] -and $node.Text) {
        $p = $node.TransformToAncestor($top).Transform((New-Object Windows.Point 0, 0))
        [pscustomobject]@{ text = $node.Text; rect = @($p.X, $p.Y, $node.ActualWidth, $node.ActualHeight) }
    }
    for ($i = 0; $i -lt [Windows.Media.VisualTreeHelper]::GetChildrenCount($node); $i++) {
        Get-Texts ([Windows.Media.VisualTreeHelper]::GetChild($node, $i)) $top
    }
}

function Save-Page([string]$name) {
    $script:window.UpdateLayout()
    $script:window.Dispatcher.Invoke([Action]{ }, [Windows.Threading.DispatcherPriority]::Background)
    $c = $script:window.Content
    $w = [int]$c.ActualWidth; $h = [int]$c.ActualHeight
    $r = New-Object Windows.Media.Imaging.RenderTargetBitmap ($w * 2), ($h * 2), 192, 192, ([Windows.Media.PixelFormats]::Pbgra32)
    $back = New-Object Windows.Media.DrawingVisual
    $d = $back.RenderOpen()
    $d.DrawRectangle($script:window.Background, $null, (New-Object Windows.Rect 0, 0, $w, $h))
    $d.Close()
    $r.Render($back); $r.Render($c)
    $e = New-Object Windows.Media.Imaging.PngBitmapEncoder
    $e.Frames.Add([Windows.Media.Imaging.BitmapFrame]::Create($r))
    $f = [IO.File]::Create((Join-Path $Out "$name.png"))
    $e.Save($f); $f.Close()
    $script:pages += [pscustomobject]@{ name = $name; width = $w; height = $h; title = $script:window.Title
                                        texts = @(Get-Texts $c $c) }
}

New-SetupWindow
$script:window.WindowStartupLocation = 'Manual'
$script:window.Left = -20000; $script:window.Top = -20000
$script:window.ShowInTaskbar = $false; $script:window.ShowActivated = $false
$script:window.Show()
$script:ui.Sub.Text = "Version $(Get-UnveilVersion)"
Save-Page '1-looking'
$script:winget = $true
$script:python = 'C:\Python\python.exe'
$new = [pscustomobject]@{ python = '3.13'; ai = $true; again = $false; other = ''; ffmpeg = $false; darktable = $true; gimp = $false }
$script:facts = $new
Show-Choices
Save-Page '2-choices'
$script:facts = [pscustomobject]@{ python = '3.15'; ai = $false; again = $true; other = ''; ffmpeg = $true; darktable = $true; gimp = $true }
Show-Choices
Save-Page '3-another-python'
$script:winget = $false
Show-Choices
Save-Page '4-no-winget'
$script:python = ''; $script:facts = $null
Show-Choices
Save-Page '5-no-python'
$script:winget = $true
foreach ($n in 'Python313', 'Ffmpeg', 'Darktable', 'Gimp', 'Desktop', 'Old') {
    $script:ui[$n].Visibility = 'Visible'; $script:ui[$n].IsEnabled = $true; $script:ui[$n].IsChecked = $true
}
Start-Work
Set-Step 'python' 'now' 'Downloading and installing it. This can take a few minutes'
Save-Page '6-installing'
Set-Details $true
Save-Page '7-details'
Set-Details $false
Show-Ready
Save-Page '8-ready'
$script:ticked = @()
Show-Ready
Save-Page '9-ready-no-shortcut'
Show-Failed "The libraries couldn't be downloaded. Check the internet connection, then try again."
Save-Page '10-failed'
$script:page = 'end'
$script:window.Close()
[IO.File]::WriteAllText((Join-Path $Out 'pages.json'), (ConvertTo-Json $script:pages -Depth 6))
