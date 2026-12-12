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
if ($markup -match '<script[^>]+src=|<link[^>]+href=|@import|url\(\s*["'']?(https?:)?//') { throw "External script/style reference found; the app must be fully self-contained." }
$net = [regex]::Matches($m.Groups[1].Value, '\b(fetch|XMLHttpRequest|WebSocket|EventSource|sendBeacon|importScripts|serviceWorker|RTCPeerConnection|WebTransport)\b') | ForEach-Object Value | Sort-Object -Unique
if ($net) { throw "Network API found in the app script ($($net -join ', ')); Office Lite must never connect anywhere." }
Write-Host "Safety checks passed ($want)"

# 3) Icon (PNG inside an .ico container, drawn locally)
Add-Type -AssemblyName System.Drawing
$bmp = New-Object Drawing.Bitmap 256, 256
$g = [Drawing.Graphics]::FromImage($bmp); $g.SmoothingMode = 'AntiAlias'; $g.TextRenderingHint = 'AntiAliasGridFit'
$rect = New-Object Drawing.Rectangle 8, 8, 240, 240
$brush = New-Object Drawing.Drawing2D.LinearGradientBrush $rect, ([Drawing.Color]::FromArgb(216, 59, 1)), ([Drawing.Color]::FromArgb(33, 115, 70)), 45.0
$blend = New-Object Drawing.Drawing2D.ColorBlend 3
$blend.Colors = @([Drawing.Color]::FromArgb(216, 59, 1), [Drawing.Color]::FromArgb(43, 87, 154), [Drawing.Color]::FromArgb(33, 115, 70)); $blend.Positions = @(0.0, 0.5, 1.0)
$brush.InterpolationColors = $blend
$path = New-Object Drawing.Drawing2D.GraphicsPath; $r = 48
$path.AddArc(8, 8, $r, $r, 180, 90); $path.AddArc(248 - $r, 8, $r, $r, 270, 90); $path.AddArc(248 - $r, 248 - $r, $r, $r, 0, 90); $path.AddArc(8, 248 - $r, $r, $r, 90, 90); $path.CloseFigure()
$g.FillPath($brush, $path)
$font = New-Object Drawing.Font 'Segoe UI', 130, ([Drawing.FontStyle]::Bold), ([Drawing.GraphicsUnit]::Pixel)
$sf = New-Object Drawing.StringFormat; $sf.Alignment = 'Center'; $sf.LineAlignment = 'Center'
$g.DrawString('O', $font, [Drawing.Brushes]::White, (New-Object Drawing.RectangleF 0, 0, 256, 256), $sf); $g.Dispose()
$ms = New-Object IO.MemoryStream; $bmp.Save($ms, [Drawing.Imaging.ImageFormat]::Png); $png = $ms.ToArray()
$ico = New-Object IO.MemoryStream; $w = New-Object IO.BinaryWriter $ico
$w.Write([uint16]0); $w.Write([uint16]1); $w.Write([uint16]1)                       # ICONDIR
$w.Write([byte]0); $w.Write([byte]0); $w.Write([byte]0); $w.Write([byte]0)            # 256x256, no palette
$w.Write([uint16]1); $w.Write([uint16]32); $w.Write([uint32]$png.Length); $w.Write([uint32]22)
$w.Write($png); $w.Flush()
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
    [ordered]@{ SPDXID = 'SPDXRef-OfficeLite'; name = 'Office Lite'; versionInfo = $ver; supplier = 'NOASSERTION'
      downloadLocation = 'NOASSERTION'; filesAnalyzed = $false; licenseConcluded = 'MIT'; licenseDeclared = 'MIT'; copyrightText = 'NOASSERTION'
      checksums = @([ordered]@{ algorithm = 'SHA256'; checksumValue = $htmlSha })
      comment = 'Single self-contained HTML file (OfficeLite.html) wrapped by a small C# launcher (launcher/OfficeLite.cs). Runtime: Microsoft Edge WebView/browser already on the PC.' }
  )
  relationships = @([ordered]@{ spdxElementId = 'SPDXRef-DOCUMENT'; relationshipType = 'DESCRIBES'; relatedSpdxElement = 'SPDXRef-OfficeLite' })
}
[IO.File]::WriteAllText((Join-Path $dist 'sbom.spdx.json'), ($sbom | ConvertTo-Json -Depth 6), (New-Object Text.UTF8Encoding $false))
Write-Host "SBOM written (Office Lite $ver, html sha256=$htmlSha)"
