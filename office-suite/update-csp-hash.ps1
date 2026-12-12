# Developer tool: run this after editing the <script> in OfficeLite.html.
# It pins the page's Content-Security-Policy to the SHA-256 of that script, so the browser
# refuses to run ANY other script (injected code, inline event handlers, javascript: links).
$path = Join-Path $PSScriptRoot 'OfficeLite.html'
$html = [IO.File]::ReadAllText($path, [Text.Encoding]::UTF8)
$m = [regex]::Match($html, '(?s)<script>(.*?)</script>')
if (-not $m.Success) { throw 'No <script> block found' }
$code = $m.Groups[1].Value -replace "`r`n", "`n" -replace "`r", "`n"   # browsers hash the LF-normalised text
$sha = [Security.Cryptography.SHA256]::Create().ComputeHash([Text.Encoding]::UTF8.GetBytes($code))
$hash = "'sha256-" + [Convert]::ToBase64String($sha) + "'"
$new = [regex]::Replace($html, "script-src [^;]+;", "script-src $hash;")
[IO.File]::WriteAllText($path, $new, (New-Object Text.UTF8Encoding($false)))
"CSP script hash set to $hash"
