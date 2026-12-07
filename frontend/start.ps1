$ErrorActionPreference = 'Stop'
$node = (Get-Command node.exe).Source
$runtime = Join-Path $PSScriptRoot '.frontend-runtime'
New-Item -ItemType Directory -Path $runtime -Force | Out-Null

$projects = [ordered]@{ 'user-frontend' = 5173; 'admin-frontend' = 5174 }
foreach ($project in $projects.Keys) {
    $url = "http://localhost:$($projects[$project])/"
    $record = Join-Path $runtime "$project.pid.json"
    if (Test-Path -LiteralPath $record) {
        $saved = Get-Content -LiteralPath $record -Raw | ConvertFrom-Json
        $running = Get-Process -Id $saved.pid -ErrorAction SilentlyContinue
        if ($running -and $running.StartTime.ToFileTimeUtc().ToString() -eq $saved.started) {
            Write-Host "Already running ${project}: $url"
            continue
        }
    }

    $process = Start-Process -FilePath $node `
        -ArgumentList 'node_modules/vite/bin/vite.js', '--host', '0.0.0.0' `
        -WorkingDirectory (Join-Path $PSScriptRoot $project) -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $runtime "$project.log") `
        -RedirectStandardError (Join-Path $runtime "$project.error.log")

    if ($process.WaitForExit(1500)) {
        Write-Warning "Could not start ${project}. See .frontend-runtime/$project.error.log"
        continue
    }

    @{ pid = $process.Id; started = $process.StartTime.ToFileTimeUtc().ToString() } |
        ConvertTo-Json | Set-Content -LiteralPath $record -Encoding UTF8
    Write-Host "Starting ${project}: $url"
}

Write-Host 'Logs: .frontend-runtime | Stop: .\stop.ps1'
