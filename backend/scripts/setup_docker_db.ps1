$ErrorActionPreference = 'Stop'

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
Push-Location $repoRoot
try {
    docker compose version *> $null
    if ($LASTEXITCODE -ne 0) {
        throw 'Docker Compose v2 was not found. Install/start Docker Desktop, then retry.'
    }

    docker compose up -d db
    if ($LASTEXITCODE -ne 0) {
        throw 'Could not start the PostGIS container. Check Docker Desktop and port 5432.'
    }

    $container = (docker compose ps -q db | Select-Object -First 1)
    if (-not $container) {
        throw 'Docker Compose did not return the PostGIS container ID.'
    }
    $container = $container.Trim()

    $ready = $false
    for ($attempt = 0; $attempt -lt 40; $attempt++) {
        docker compose exec -T db pg_isready -U postgres -d bmc_encroachment *> $null
        if ($LASTEXITCODE -eq 0) {
            $ready = $true
            break
        }
        Start-Sleep -Seconds 2
    }
    if (-not $ready) {
        throw 'PostGIS did not become ready within 80 seconds.'
    }

    $migrationDir = Join-Path $PSScriptRoot '..\migrations'
    $migrations = Get-ChildItem -Path $migrationDir -Filter '*.sql' | Sort-Object Name
    foreach ($migration in $migrations) {
        $containerFile = "/tmp/$($migration.Name)"
        Write-Host "Applying $($migration.Name)..."
        docker cp $migration.FullName "$($container):$containerFile" *> $null
        if ($LASTEXITCODE -ne 0) {
            throw "Could not copy $($migration.Name) into the PostGIS container."
        }
        docker exec $container psql -U postgres -d bmc_encroachment -v ON_ERROR_STOP=1 -f $containerFile
        if ($LASTEXITCODE -ne 0) {
            throw "Migration failed: $($migration.Name)"
        }
    }

    Write-Host 'PostGIS is ready and all migrations were applied.' -ForegroundColor Green
}
finally {
    Pop-Location
}
