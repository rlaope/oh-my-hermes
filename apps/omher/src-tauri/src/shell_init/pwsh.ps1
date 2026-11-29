# omher's shell integration for PowerShell: Windows PowerShell 5.1 and PowerShell 7 (docs/OMHER-BOUNDARY.md rule 67;
# src-tauri/src/shell_init.rs passes this text, its comment lines taken out, as `-NoExit -EncodedCommand <base64>`).
#
# It is a command, not a script file, so no execution policy stops it, and nothing is written to disk. It runs after
# the person's profiles when PowerShell runs them first ("-NoExit: Doesn't exit after running startup commands.",
# about_Pwsh); the documents do not state that order, so it does not depend on it: a profile that defines `prompt`
# after this ran replaces the wrapped prompt, and the shell then simply sends no marks.
#
# It changes only `prompt` (wrapped: the person's own prompt still draws the prompt, with the last command's `$?` and
# `$LASTEXITCODE` as it would have seen them) and, once PSReadLine's `PSConsoleHostReadLine` exists, that function
# (wrapped: the line goes back unchanged; only whether it is empty is looked at). It sends OSC 133 A and B around the
# prompt, C after a command line is read (no command text), D with the exit code at the next prompt, and OSC 7 with
# the folder when it is a file-system folder. When another integration already sends OSC 133 marks (a function
# holds `]133;`, or the person's prompt returns one) it sends none and only reports the folder. It reads no history,
# sends nothing anywhere, runs no program and starts nothing. Not in ConstrainedLanguage mode (it then does nothing).
try {
  if ($ExecutionContext.SessionState.LanguageMode -eq 'FullLanguage' -and -not (Test-Path variable:global:__omher_si_prompt)) {
    $global:__omher_si_e = [string][char]27
    $global:__omher_si_a = [string][char]7
    $global:__omher_si_ran = $false
    $global:__omher_si_ok = $true
    $global:__omher_si_readline = $null
    $global:__omher_si_marks = $true
    foreach ($f in Get-ChildItem function:) {
      if (([string]$f.Definition).Contains(']133;')) {
        $global:__omher_si_marks = $false
        break
      }
    }
    $global:__omher_si_prompt = $function:prompt

    # OSC 7: file://<this computer>/<the folder, percent-encoded byte by byte>; nothing for a registry drive or a
    # network share
    function global:__omher_si_cwd {
      $loc = $ExecutionContext.SessionState.Path.CurrentLocation
      if ($loc.Provider.Name -ne 'FileSystem') { return '' }
      $path = [string]$loc.ProviderPath
      if ($path.StartsWith('\\')) { return '' }
      $path = $path.Replace('\', '/')
      if (-not $path.StartsWith('/')) { $path = '/' + $path }
      $sb = New-Object System.Text.StringBuilder
      foreach ($b in [System.Text.Encoding]::UTF8.GetBytes($path)) {
        $c = [char]$b
        if (($b -ge 48 -and $b -le 57) -or ($b -ge 65 -and $b -le 90) -or ($b -ge 97 -and $b -le 122) -or '/._~-'.IndexOf($c) -ge 0) {
          [void]$sb.Append($c)
        } else {
          [void]$sb.Append('%' + $b.ToString('X2'))
        }
      }
      $global:__omher_si_e + ']7;file://' + [System.Net.Dns]::GetHostName() + $sb.ToString() + $global:__omher_si_a
    }

    # C once PSReadLine reads the line: wraps its PSConsoleHostReadLine the first time it is there
    function global:__omher_si_hook {
      if ($null -ne $global:__omher_si_readline) { return }
      $rl = Get-Command PSConsoleHostReadLine -CommandType Function -ErrorAction Ignore
      if (-not $rl) { return }
      $global:__omher_si_readline = $rl.ScriptBlock
      function global:PSConsoleHostReadLine {
        if (-not $global:__omher_si_ok) { Write-Error 'omher' -ErrorAction Ignore }
        $line = & $global:__omher_si_readline
        try {
          if (-not [string]::IsNullOrWhiteSpace([string]$line)) {
            $global:__omher_si_ran = $true
            if ($global:__omher_si_marks) { [Console]::Write($global:__omher_si_e + ']133;C' + $global:__omher_si_a) }
          }
        } catch {
        }
        $line
      }
    }

    # anything of omher's that fails falls back to the person's own prompt as it is
    function global:prompt {
      $ok = $global:?
      $native = $global:LASTEXITCODE
      try {
        __omher_si_marked $ok $native
      } catch {
        $global:LASTEXITCODE = $native
        if ($null -ne $global:__omher_si_prompt) { & $global:__omher_si_prompt } else { 'PS> ' }
      }
    }

    function global:__omher_si_marked($ok, $native) {
      $code = 1
      if ($ok) { $code = 0 } elseif ($native -is [int] -and $native -ne 0) { $code = $native }
      $global:__omher_si_ok = $ok
      __omher_si_hook
      $p = ''
      if ($null -ne $global:__omher_si_prompt) {
        # the person's prompt sees the command's own $LASTEXITCODE and $? (a failed statement right before it; an
        # assignment in between would make $? true again)
        $global:LASTEXITCODE = $native
        if (-not $ok) { Write-Error 'omher' -ErrorAction Ignore }
        $p = -join @(& $global:__omher_si_prompt)
      }
      $global:LASTEXITCODE = $native
      if ([string]::IsNullOrEmpty($p)) { $p = 'PS> ' }
      if ($global:__omher_si_marks -and $p.Contains(']133;')) { $global:__omher_si_marks = $false }
      $out = ''
      if ($global:__omher_si_marks -and $global:__omher_si_ran) { $out += $global:__omher_si_e + ']133;D;' + $code + $global:__omher_si_a }
      $global:__omher_si_ran = $false
      $out += __omher_si_cwd
      if ($global:__omher_si_marks) {
        $out += $global:__omher_si_e + ']133;A' + $global:__omher_si_a + $p + $global:__omher_si_e + ']133;B' + $global:__omher_si_a
      } else {
        $out += $p
      }
      $global:LASTEXITCODE = $native
      $out
    }
  }
} catch {
}
