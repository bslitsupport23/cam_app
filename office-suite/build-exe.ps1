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
#    - exactly one <script> element, inline (no src)
#    - exactly one CSP <meta>, and its policy must be EXACTLY the expected strict policy with this hash
#      (a weaker policy, or the right hash text hidden somewhere else, fails the build)
$scripts = [regex]::Matches($html, '(?is)<script\b')
if ($scripts.Count -ne 1) { throw "The page must contain exactly one <script> element (found $($scripts.Count))." }
$m = [regex]::Match($html, '(?s)<script>(.*?)</script>')
if (-not $m.Success) { throw "The app script must be a plain inline <script>...</script>." }
$sha = [Security.Cryptography.SHA256]::Create().ComputeHash([Text.Encoding]::UTF8.GetBytes($m.Groups[1].Value))
$want = "'sha256-" + [Convert]::ToBase64String($sha) + "'"
$policy = "default-src 'none'; script-src $want; style-src 'unsafe-inline'; img-src data: blob:; media-src data: blob:; font-src 'none'; connect-src 'none'; frame-src 'none'; child-src 'none'; worker-src 'none'; object-src 'none'; manifest-src 'none'; form-action 'none'; base-uri 'none'"
# The markup is checked the way a browser parses it, not as loose text (comments, character references and
# implied </head> must not be able to hide, disguise or move the real policy):
#  a) the file must START with these exact bytes, so the strict CSP <meta> is a real element inside <head>.
#     Extra CSP tags elsewhere could only ADD restrictions (browsers enforce every policy), never remove them.
$prefix = "<!DOCTYPE html>`n<html lang=`"en`">`n<head>`n<meta charset=`"utf-8`">`n<meta name=`"viewport`" content=`"width=device-width, initial-scale=1`">`n" +
  "<!-- 100% offline lock: the browser itself refuses ANY network request from this page`n     (no scripts, styles, fonts, images, frames or connections from outside). Images only from data:/blob:. -->`n" +
  "<meta http-equiv=`"Content-Security-Policy`" content=`"$policy`">`n"
if (-not $html.StartsWith($prefix, [StringComparison]::Ordinal)) { throw "The page must start with the fixed head and the exact strict CSP with the current script hash. Run update-csp-hash.ps1 (or restore the head) and commit.`nExpected policy: $policy" }
$body = $m.Groups[1].Value
#  b) the script body must not be able to end early or switch the HTML parser into another state
if ($body -match '(?i)</script|<!--|<script') { throw "The app script must not contain '</script', '<script' or '<!--' (write them split, e.g. '<' + '/script')." }
#  Everything OUTSIDE the script (before and after it) is checked as a real HTML tokenizer would see it.
#  It must consist only of plain text and strictly well-formed tags, so no attribute value, raw-text element
#  (textarea, title, xmp, noscript...) or comment can stay open across the <script> and turn it into text
#  (which would make the script body be read as markup).
$markup = $html.Substring(0, $m.Index) + "`n" + $html.Substring($m.Index + $m.Length)
#  c) CSS must not contain markup (a '</style x>' would end the style early) or load anything
$styles = [regex]::Matches($markup, '(?s)<style>(.*?)</style>')
foreach ($s in $styles) { if ($s.Groups[1].Value -match '<|@import|url\(\s*["'']?(?!data:)') { throw "The stylesheet may not contain '<', @import or a url() that is not data:." } }
$tags = [regex]::Replace($markup, '(?s)<style>.*?</style>', '<style></style>')
#  d) only plain comments: no '<' or '>' inside, so '<!-->' / '--!>' tricks cannot make the browser and this check disagree
$tags = [regex]::Replace($tags, '<!--[^<>]*?-->', '')
if ($tags -match '<!--|-->|<!\[CDATA\[') { throw "Only plain HTML comments (without < or >) are allowed in the markup." }
#  e) strict tags only: quoted attribute values may not contain < > or & (no character references, nothing
#     that can end a tag early); every '<' outside the script must start such a tag
$tagRe = '<!DOCTYPE html>|</[a-zA-Z][a-zA-Z0-9-]*\s*>|<[a-zA-Z][a-zA-Z0-9-]*(?:\s+[a-zA-Z_:][-a-zA-Z0-9_:.]*(?:\s*=\s*(?:"[^"<>&]*"|''[^''<>&]*''|[^\s"''=<>`&]+))?)*\s*/?>'
$leftover = [regex]::Replace($tags, $tagRe, '')
if ($leftover -match '<') { throw "Markup outside the script must be plain, well-formed tags (no '<', '>' or '&' inside attribute values)." }
$names = [regex]::Matches($tags, '<([a-zA-Z][a-zA-Z0-9-]*)') | ForEach-Object { $_.Groups[1].Value.ToLowerInvariant() }
$banned = 'script','textarea','title','xmp','noscript','noembed','noframes','plaintext','template','iframe','frame','frameset','object','embed','applet','base','form','portal','fencedframe','svg','math','meta','link'
$bad = $names | Where-Object { $banned -contains $_ } | Group-Object | ForEach-Object { "$($_.Name) x$($_.Count)" }
#  the only allowed ones: 6 fixed <meta>, 1 <title>, 1 icon <link> (all in the head)
$allowed = @{ 'meta x6' = 1; 'title x1' = 1; 'link x1' = 1 }
foreach ($b in $bad) { if (-not $allowed.ContainsKey($b)) { throw "Element not allowed outside the script (or wrong count): $b" } }
if ([regex]::Matches($tags, '(?i)<title>Office Lite</title>').Count -ne 1) { throw "The <title> must be exactly <title>Office Lite</title>." }
#  f) exactly the expected http-equiv tags; only the inline data: icon link; URL attributes only data: or #
if ([regex]::Matches($tags, '(?i)http-equiv').Count -ne 2 -or [regex]::Matches($tags, '(?i)http-equiv="Content-Security-Policy"').Count -ne 1 -or [regex]::Matches($tags, '(?i)http-equiv="x-dns-prefetch-control"').Count -ne 1) { throw "Only the CSP and x-dns-prefetch-control http-equiv tags are allowed." }
if ($tags -match '(?i)\bsrcdoc\b') { throw "srcdoc is not allowed." }
$links = [regex]::Matches($tags, '(?i)<link\b[^>]*>')
foreach ($l in $links) { if ($l.Value -cnotmatch '^<link rel="icon" type="image/svg\+xml" href="data:[^"]*">$') { throw "Only the inline data: icon <link> is allowed." } }
if ([regex]::Matches($tags, '(?i)[\s"''/](href|xlink:href|src|srcset|imagesrcset|action|formaction|poster|background|ping|data|codebase|cite|longdesc|manifest|archive|lowsrc|dynsrc)\s*=\s*(?!["'']?\s*(data:|#))').Count) { throw "External URL found in the markup; the app must be fully self-contained." }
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
