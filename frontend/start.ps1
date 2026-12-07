$ErrorActionPreference = 'Stop'
$node = (Get-Command node.exe).Source
$projects = 'user-frontend', 'admin-frontend'
$runtime = Join-Path $PSScriptRoot '.frontend-runtime'
New-Item -ItemType Directory -Path $runtime -Force | Out-Null

foreach ($project in $projects) {
    $record = Join-Path $runtime "$project.pid.json"
    if (Test-Path -LiteralPath $record) {
        $saved = Get-Content -LiteralPath $record -Raw | ConvertFrom-Json
        $running = Get-Process -Id $saved.pid -ErrorAction SilentlyContinue
        if ($running -and $running.StartTime.ToFileTimeUtc().ToString() -eq $saved.started) {
            Write-Host "Already running ${project} (PID $($running.Id))"
            continue
        }
    }

    $projectRoot = Join-Path $PSScriptRoot $project
    if (-not (Test-Path -LiteralPath (Join-Path $projectRoot 'node_modules/vite/bin/vite.js'))) {
        throw "Vite is missing. Run npm ci in $projectRoot before starting the frontends."
    }

    $stdout = Join-Path $runtime "$project.log"
    $stderr = Join-Path $runtime "$project.error.log"
    $process = Start-Process -FilePath $node `
        -ArgumentList 'node_modules/vite/bin/vite.js' `
        -WorkingDirectory $projectRoot -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput $stdout `
        -RedirectStandardError $stderr

    try {
        $deadline = [DateTime]::UtcNow.AddSeconds(15)
        do {
            if ($process.WaitForExit(200)) {
                $details = Get-Content -LiteralPath $stderr -Raw
                throw "Could not start ${project} (exit $($process.ExitCode)). $details"
            }
            $ready = Select-String -LiteralPath $stdout -Pattern 'http://127\.0\.0\.1:\d+/' | Select-Object -First 1
        } until ($ready -or [DateTime]::UtcNow -ge $deadline)
        if (-not $ready) { throw "Timed out starting ${project}. See $stdout and $stderr" }

        @{ pid = $process.Id; started = $process.StartTime.ToFileTimeUtc().ToString() } |
            ConvertTo-Json | Set-Content -LiteralPath $record -Encoding UTF8
        Write-Host "Started ${project}: $($ready.Matches[0].Value)"
    } catch {
        if (-not $process.HasExited) { Stop-Process -InputObject $process -ErrorAction Stop }
        throw
    }
}

Write-Host 'Logs: .frontend-runtime | Stop: .\stop.ps1'
