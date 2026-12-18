$out = Join-Path $PSScriptRoot "out\restart_8765.log"
function W($m) { ("[{0}] {1}" -f (Get-Date -Format "HH:mm:ss"), $m) | Out-File -Append -Encoding utf8 $out }
"---" | Out-File -Encoding utf8 $out
W "begin, user=$env:USERNAME"
$c = Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
if ($c) {
    W ("listener pid=" + $c.OwningProcess + " -> kill")
    Stop-Process -Id $c.OwningProcess -Force -ErrorAction SilentlyContinue
} else {
    W "no listener on 8765"
}
$back = $false
for ($i = 1; $i -le 40; $i++) {
    Start-Sleep -Seconds 2
    $n = Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($n) { W ("back after " + ($i * 2) + "s, new pid=" + $n.OwningProcess); $back = $true; break }
}
if (-not $back) { W "not back within 80s" }
