# Runs every test file at the same time and prints the output of those that fail.
$root = Split-Path $PSScriptRoot
$py = Join-Path $root '.venv\Scripts\python.exe'
$out = Join-Path ([IO.Path]::GetTempPath()) "muse-tests-$PID"
New-Item -ItemType Directory $out | Out-Null
$runs = foreach ($file in Get-ChildItem (Join-Path $root 'tests') -Filter 'test_*.py') {
    $log = Join-Path $out "$($file.BaseName).txt"
    # A folder of its own for each file: parallel runs would otherwise clear each other's temporary files.
    $arguments = "-m pytest `"$($file.FullName)`" -q --basetemp `"$(Join-Path $out $file.BaseName)`""
    $p = Start-Process $py $arguments -WorkingDirectory $root -NoNewWindow -PassThru -RedirectStandardOutput $log -RedirectStandardError "$log.err"
    $null = $p.Handle  # keeps the exit code readable
    [pscustomobject]@{ Name = $file.BaseName; Process = $p; Log = $log }
}
$failed = 0
foreach ($run in $runs) {
    $run.Process.WaitForExit()
    if ($run.Process.ExitCode) { $failed++; Write-Host "FAILED  $($run.Name)" -ForegroundColor Red; Get-Content $run.Log, "$($run.Log).err" -Tail 60 }
    else { Write-Host "passed  $($run.Name)" -ForegroundColor Green }
}
Remove-Item $out -Recurse -Force -ErrorAction SilentlyContinue
exit $failed
