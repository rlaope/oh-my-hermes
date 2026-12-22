$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$base = ("$env:LOCALAPPDATA").Trim()
if (!$base) { $base = ("$env:USERPROFILE").Trim() + '\AppData\Local' }
$h = ("$env:HERMES_HOME").Trim()
$homes = @(
    if ($h -match '^(.+)[\\/]profiles[\\/][^\\/]+[\\/]*$') { $Matches[1] }
    if ($h) { $h }
    "$base\hermes"
)
function usable($p) {
    $p -match '^[a-z]:[\\/].+\.exe$' -and [IO.File]::Exists($p)
}
function discover {
    $p = ("$env:OMHER_HERMES_PYTHON").Trim()
    if (usable $p) { return $p }
    foreach ($h in $homes) {
        foreach ($bin in "$h\hermes-agent\.hermes\bin", "$h\bin") {
            foreach ($ext in 'exe', 'cmd') {
                $file = "$bin\hermes.$ext"
                if (![IO.File]::Exists($file)) { continue }
                try {
                    if (([IO.FileInfo]$file).Length -gt 4194304) { continue }
                    $s = [IO.File]::ReadAllText($file)
                    if ($ext -eq 'exe') {
                        if ($s -notmatch '#!"?([a-z]:[\\/][^"\r\n\x00]+?\.exe)"? -I[\r\n]+PK\x03\x04') { continue }
                        $p = $Matches[1]
                    } else {
                        $lines = $s -split '\r?\n'
                        if ($lines[0].Trim() -ne '@echo off') { continue }
                        $line = $lines | Select-Object -Skip 1 | ForEach-Object { $_.Trim() } | Where-Object { $_ } | Select-Object -First 1
                        if (!$line -or $line -notmatch '^(?:"(?<p>[^"]+)"|''(?<p>[^'']+)''|(?<p>\S+))(?:\s|$)') { continue }
                        $p = $Matches.p
                    }
                    if (usable $p) { return $p }
                } catch { continue }
            }
        }
        foreach ($v in 'venv', '.venv') {
            $p = "$h\hermes-agent\$v\Scripts\python.exe"
            if (usable $p) { return $p }
        }
    }
}
$py = discover
if (!$py) { [Console]::WriteLine("OMHER_PEER_NO_HERMES $($homes[0])"); exit 3 }
$start = "import sys,hashlib;print('OMHER_PEER_BOOT',flush=True);b=sys.stdin.buffer.read(BOOT_SIZE);exec(b) if len(b)==BOOT_SIZE and hashlib.sha256(b).hexdigest()=='BOOT_HASH' else (print('OMHER_PEER_BAD_COPY',flush=True),sys.exit(5))"
& $py -I -B -u -X utf8 -c $start BRIDGE_HASH BRIDGE_SIZE BRIDGE_PORT
exit $LASTEXITCODE