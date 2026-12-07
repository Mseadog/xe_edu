$ErrorActionPreference = 'Stop'
$runtime = Join-Path $PSScriptRoot '.frontend-runtime'
foreach ($project in 'user-frontend', 'admin-frontend') {
    $record = Join-Path $runtime "$project.pid.json"
    if (Test-Path -LiteralPath $record) {
        $saved = Get-Content -LiteralPath $record -Raw | ConvertFrom-Json
        $running = Get-Process -Id $saved.pid -ErrorAction SilentlyContinue
        if ($running -and $running.StartTime.ToFileTimeUtc().ToString() -eq $saved.started) {
            taskkill.exe /PID $running.Id /T /F | Out-Null
            if ($LASTEXITCODE -ne 0) { throw "Could not stop $project" }
            Write-Host "Stopped $project"
        } else {
            Write-Host "Not running: $project"
        }
        Remove-Item -LiteralPath $record
    } else {
        Write-Host "Not running: $project"
    }
}
