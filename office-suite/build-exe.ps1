# Builds dist\OfficeLite.exe (used by GitHub Actions, also works locally on any Windows PC).
# Needs only what ships with Windows: PowerShell + the .NET Framework C# compiler. Nothing is downloaded.
$ErrorActionPreference = 'Stop'
$here = $PSScriptRoot
$dist = Join-Path $here 'dist'
$work = Join-Path $here 'obj'
New-Item -ItemType Directory -Force $dist, $work | Out-Null

# 1) App page with LF line endings (stable no matter how git checked it out)
$html = [IO.File]::ReadAllText((Join-Path $here 'OfficeLite.html'), [Text.Encoding]::UTF8) -replace "`r`n", "`n"
$embedded = Join-Path $work 'OfficeLite.html'
[IO.File]::WriteAllText($embedded, $html, (New-Object Text.UTF8Encoding($false)))

# 2) Safety gate: the CSP must be pinned to the hash of the script that is actually shipped
$m = [regex]::Match($html, '(?s)<script>(.*?)</script>')
$sha = [Security.Cryptography.SHA256]::Create().ComputeHash([Text.Encoding]::UTF8.GetBytes($m.Groups[1].Value))
$want = "'sha256-" + [Convert]::ToBase64String($sha) + "'"
if ($html -notmatch [regex]::Escape("script-src $want;")) { throw "CSP hash does not match the script. Run update-csp-hash.ps1 and commit." }
if ($html -match "script-src[^;]*unsafe-inline") { throw "CSP must not allow unsafe-inline scripts." }
$markup = $html.Replace($m.Groups[1].Value, '')   # page markup and CSS, without the app script
if ($markup -match '<script[^>]+src=|<link[^>]+href=(?!["'']data:)|@import|url\(\s*["'']?(https?:)?//') { throw "External script/style reference found; the app must be fully self-contained." }
$net = [regex]::Matches($m.Groups[1].Value, '\b(fetch|XMLHttpRequest|WebSocket|EventSource|sendBeacon|importScripts|serviceWorker|RTCPeerConnection|WebTransport)\b') | ForEach-Object Value | Sort-Object -Unique
if ($net) { throw "Network API found in the app script ($($net -join ', ')); Office Lite must never connect anywhere." }
Write-Host "Safety checks passed ($want)"

# 3) Icon: original steel design (brushed steel plate, molten-steel slab, "BSL" mark), drawn locally at
#    16/24/32/48/256 px so it stays sharp on the taskbar. PNG images inside an .ico container.
Add-Type -AssemblyName System.Drawing
function New-SteelIcon([int]$S) {
  $bmp = New-Object Drawing.Bitmap $S, $S
  $g = [Drawing.Graphics]::FromImage($bmp); $g.SmoothingMode = 'AntiAlias'; $g.TextRenderingHint = 'AntiAliasGridFit'; $g.InterpolationMode = 'HighQualityBicubic'
  $k = $S / 64.0; $m = [math]::Max(0.5, 2 * $k); $wd = $S - 2 * $m; $rr = [math]::Max(2, 12 * $k)
  $path = New-Object Drawing.Drawing2D.GraphicsPath
  $path.AddArc($m, $m, $rr, $rr, 180, 90); $path.AddArc($m + $wd - $rr, $m, $rr, $rr, 270, 90)
  $path.AddArc($m + $wd - $rr, $m + $wd - $rr, $rr, $rr, 0, 90); $path.AddArc($m, $m + $wd - $rr, $rr, $rr, 90, 90); $path.CloseFigure()
  $rect = New-Object Drawing.RectangleF 0, 0, $S, $S
  $steel = New-Object Drawing.Drawing2D.LinearGradientBrush $rect, ([Drawing.Color]::Black), ([Drawing.Color]::Black), 90.0
  $cb = New-Object Drawing.Drawing2D.ColorBlend 4
  $cb.Colors = @([Drawing.Color]::FromArgb(176, 190, 204), [Drawing.Color]::FromArgb(92, 112, 133), [Drawing.Color]::FromArgb(38, 58, 82), [Drawing.Color]::FromArgb(18, 30, 46))
  $cb.Positions = @(0.0, 0.28, 0.62, 1.0); $steel.InterpolationColors = $cb
  $g.FillPath($steel, $path)
  $g.SetClip($path)
  # brushed-metal sheen
  $sheen = New-Object Drawing.SolidBrush ([Drawing.Color]::FromArgb(40, 255, 255, 255))
  $g.FillRectangle($sheen, 0, 0, $S, [single](14 * $k))
  # molten steel slab
  $slab = New-Object Drawing.RectangleF 0, ([single](45 * $k)), $S, ([single](11 * $k))
  $hot = New-Object Drawing.Drawing2D.LinearGradientBrush $slab, ([Drawing.Color]::Black), ([Drawing.Color]::Black), 0.0
  $hb = New-Object Drawing.Drawing2D.ColorBlend 3
  $hb.Colors = @([Drawing.Color]::FromArgb(255, 196, 0), [Drawing.Color]::FromArgb(255, 106, 0), [Drawing.Color]::FromArgb(200, 40, 0)); $hb.Positions = @(0.0, 0.5, 1.0); $hot.InterpolationColors = $hb
  $g.FillRectangle($hot, $slab)
  $glow = New-Object Drawing.SolidBrush ([Drawing.Color]::FromArgb(90, 255, 140, 0))
  $g.FillRectangle($glow, 0, [single](42 * $k), $S, [single](3 * $k))
  $g.ResetClip()
  $edge = New-Object Drawing.Pen ([Drawing.Color]::FromArgb(140, 12, 20, 32)), ([single][math]::Max(1, 1.2 * $k)); $g.DrawPath($edge, $path)
  # "BSL" mark
  $fs = if ($S -le 24) { 27 * $k } else { 23 * $k }
  $font = New-Object Drawing.Font 'Segoe UI', ([single]$fs), ([Drawing.FontStyle]::Bold), ([Drawing.GraphicsUnit]::Pixel)
  $sf = New-Object Drawing.StringFormat; $sf.Alignment = 'Center'; $sf.LineAlignment = 'Center'
  $txt = New-Object Drawing.RectangleF 0, ([single](3 * $k)), $S, ([single](40 * $k))
  if ($S -ge 32) { $sh = New-Object Drawing.SolidBrush ([Drawing.Color]::FromArgb(120, 0, 0, 0)); $g.DrawString('BSL', $font, $sh, (New-Object Drawing.RectangleF ([single](1.2 * $k)), ([single](4.2 * $k)), $S, ([single](40 * $k))), $sf) }
  $g.DrawString('BSL', $font, [Drawing.Brushes]::White, $txt, $sf)
  $g.Dispose()
  $ms = New-Object IO.MemoryStream; $bmp.Save($ms, [Drawing.Imaging.ImageFormat]::Png); $bmp.Dispose()
  return ,$ms.ToArray()
}
$sizes = 16, 24, 32, 48, 256
$pngs = @(); foreach ($s in $sizes) { $pngs += ,(New-SteelIcon $s) }
$ico = New-Object IO.MemoryStream; $w = New-Object IO.BinaryWriter $ico
$w.Write([uint16]0); $w.Write([uint16]1); $w.Write([uint16]$sizes.Count)           # ICONDIR
$off = 6 + 16 * $sizes.Count
for ($i = 0; $i -lt $sizes.Count; $i++) {
  $d = if ($sizes[$i] -ge 256) { 0 } else { $sizes[$i] }
  $w.Write([byte]$d); $w.Write([byte]$d); $w.Write([byte]0); $w.Write([byte]0)
  $w.Write([uint16]1); $w.Write([uint16]32); $w.Write([uint32]$pngs[$i].Length); $w.Write([uint32]$off); $off += $pngs[$i].Length
}
foreach ($p in $pngs) { $w.Write($p) }
$w.Flush()
[IO.File]::WriteAllBytes((Join-Path $work 'icon-256.png'), $pngs[4])
$icon = Join-Path $work 'OfficeLite.ico'; [IO.File]::WriteAllBytes($icon, $ico.ToArray())

# 4) Compile
$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path $csc)) { $csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework\v4.0.30319\csc.exe' }
$exe = Join-Path $dist 'OfficeLite.exe'
& $csc /nologo /target:winexe /optimize+ /platform:anycpu "/out:$exe" "/win32icon:$icon" "/resource:$embedded,OfficeLite.html" /reference:System.Windows.Forms.dll (Join-Path $here 'launcher\OfficeLite.cs')
if ($LASTEXITCODE -ne 0) { throw "C# compile failed" }

# 5) Checksum
$h = (Get-FileHash $exe -Algorithm SHA256).Hash.ToLower()
"$h  OfficeLite.exe" | Out-File -Encoding ascii (Join-Path $dist 'SHA256SUMS.txt')
Write-Host "Built $exe ($([math]::Round((Get-Item $exe).Length / 1KB)) KB)  sha256=$h"

# 6) SBOM (SPDX 2.3). Office Lite ships no third-party code, so the only package is Office Lite itself.
#    The hash is of the embedded HTML app with LF line endings (unchanged by code-signing); the exe hash is in SHA256SUMS.txt.
$src = Join-Path $here 'OfficeLite.html'
$ver = [regex]::Match([IO.File]::ReadAllText($src), "APP_VERSION = '([0-9.]+)'").Groups[1].Value
if (-not $ver) { throw 'APP_VERSION not found in OfficeLite.html' }
$htmlSha = (Get-FileHash $embedded -Algorithm SHA256).Hash.ToLower()
$now = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
$sbom = [ordered]@{
  spdxVersion = 'SPDX-2.3'; dataLicense = 'CC0-1.0'; SPDXID = 'SPDXRef-DOCUMENT'
  name = "Office Lite $ver"; documentNamespace = "https://spdx.org/spdxdocs/office-lite-$ver-$htmlSha"
  creationInfo = [ordered]@{ created = $now; creators = @('Tool: office-suite/build-exe.ps1'); comment = 'No third-party libraries, fonts, images or runtime downloads are included. Build tool (not shipped): csc.exe from the .NET Framework 4.x that is part of Windows.' }
  packages = @(
    [ordered]@{ SPDXID = 'SPDXRef-OfficeLite'; name = 'Office Lite'; versionInfo = $ver; supplier = 'Organization: BSL IT Support'
      downloadLocation = 'NOASSERTION'; filesAnalyzed = $false; licenseConcluded = 'MIT'; licenseDeclared = 'MIT'; copyrightText = 'Copyright (c) 2026 BSL IT Support'
      checksums = @([ordered]@{ algorithm = 'SHA256'; checksumValue = $htmlSha })
      comment = 'Single self-contained HTML file (OfficeLite.html) wrapped by a small C# launcher (launcher/OfficeLite.cs). Runtime: Microsoft Edge WebView/browser already on the PC.' }
  )
  relationships = @([ordered]@{ spdxElementId = 'SPDXRef-DOCUMENT'; relationshipType = 'DESCRIBES'; relatedSpdxElement = 'SPDXRef-OfficeLite' })
}
[IO.File]::WriteAllText((Join-Path $dist 'sbom.spdx.json'), ($sbom | ConvertTo-Json -Depth 6), (New-Object Text.UTF8Encoding $false))
Write-Host "SBOM written (Office Lite $ver, html sha256=$htmlSha)"
