param([switch]$Configure)

$ErrorActionPreference = 'Stop'
Set-Location (Split-Path -Parent $PSScriptRoot)
$root = (Get-Location).Path
$state = Join-Path $root 'data\launcher'
New-Item -ItemType Directory -Force -Path $state | Out-Null
$server = $null

function Run-Native {
    param([string]$Program, [string[]]$Arguments)
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Command failed ($LASTEXITCODE): $Program"
    }
}

function Find-Program {
    param([string]$Name, [string[]]$Paths = @())
    $command = Get-Command $Name -ErrorAction SilentlyContinue
    if ($command) { return $command.Source }
    foreach ($path in $Paths) {
        if ($path -and (Test-Path -LiteralPath $path -PathType Leaf)) { return $path }
    }
    return $null
}

function Read-State {
    param([string]$Name)
    $path = Join-Path $state $Name
    if (Test-Path -LiteralPath $path) { return (Get-Content -LiteralPath $path -Raw).Trim() }
    return ''
}

function Write-State {
    param([string]$Name, [string]$Value)
    Set-Content -LiteralPath (Join-Path $state $Name) -Value $Value -Encoding ASCII
}

function Test-Http {
    param([string]$Url)
    try { return Invoke-RestMethod -Uri $Url -TimeoutSec 5 -ErrorAction Stop }
    catch { return $null }
}

function Test-Port {
    param([int]$Port)
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $task = $client.ConnectAsync('127.0.0.1', $Port)
        return ($task.Wait(500) -and $client.Connected)
    } catch { return $false }
    finally { $client.Dispose() }
}

function Get-Fingerprint {
    param([string[]]$Paths)
    $lines = foreach ($path in ($Paths | Sort-Object)) {
        if (Test-Path -LiteralPath $path -PathType Leaf) {
            (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash
        }
    }
    # The state is local and only used for deciding whether to rebuild.
    return ($lines -join ':')
}

function Test-Docker {
    param([string]$Docker)
    try {
        & $Docker info --format '{{.ServerVersion}}' 2>$null | Out-Null
        return ($LASTEXITCODE -eq 0)
    } catch { return $false }
}

function Start-Database {
    param([string]$Python, [Security.SecureString]$Password)
    $docker = Find-Program 'docker.exe' @(
        "$env:ProgramFiles\Docker\Docker\resources\bin\docker.exe",
        "$env:LOCALAPPDATA\Programs\DockerDesktop\resources\bin\docker.exe"
    )
    if (-not $docker) { throw 'Docker Desktop is required for PostgreSQL. Install it first.' }

    if (-not (Test-Docker $docker)) {
        Write-Host 'Starting Docker Desktop...' -ForegroundColor Cyan
        $desktop = Find-Program 'Docker Desktop.exe' @(
            "$env:ProgramFiles\Docker\Docker\Docker Desktop.exe",
            "$env:LOCALAPPDATA\Programs\DockerDesktop\Docker Desktop.exe"
        )
        if ($desktop) { Start-Process -FilePath $desktop | Out-Null }
        else { Write-Host 'Open Docker Desktop from the Start menu.' }
        $deadline = (Get-Date).AddMinutes(3)
        while (-not (Test-Docker $docker)) {
            if ((Get-Date) -ge $deadline) { throw 'Docker is not ready. Open Docker Desktop and run Start.cmd again.' }
            Start-Sleep -Seconds 3
        }
    }
    $env:POSTGRES_PASSWORD = [System.Net.NetworkCredential]::new('', $Password).Password
    $encoded = [Uri]::EscapeDataString($env:POSTGRES_PASSWORD)
    $env:DATABASE_URL = "postgresql://knowledge:$encoded@127.0.0.1:5433/knowledge"
    Write-Host 'Starting PostgreSQL (existing Docker volume is retained)...' -ForegroundColor Cyan
    Run-Native $docker @('compose','-f','compose.postgres.yaml','up','-d','--wait')
    # Confirm the existing password before persisting the launcher configuration.
    $connected = $false
    try {
        & $Python -c "import os, psycopg; psycopg.connect(os.environ['DATABASE_URL'], connect_timeout=5).close()" 2>$null
        $connected = ($LASTEXITCODE -eq 0)
    } catch { $connected = $false }
    if (-not $connected) {
        throw 'Database authentication failed. Run Start.cmd -Configure and enter the original PostgreSQL password. No data has been reset.'
    }
}

try {
    Write-Host 'AI Knowledge Assistant' -ForegroundColor Cyan
    Write-Host 'Press Ctrl+C to stop the application server.'
    if (Test-Port 8000) { throw 'Port 8000 is already in use. Stop the previous server before launching again.' }

    $mode = Read-State 'database.txt'
    if ($Configure -or -not $mode) {
        Write-Host ''
        Write-Host 'Choose the database you already use. The two databases are not synchronized.'
        Write-Host '1. PostgreSQL (Docker, recommended for existing PostgreSQL users)'
        Write-Host '2. SQLite (no Docker required)'
        $choice = Read-Host 'Enter 1 or 2'
        switch ($choice) {
            '1' { $mode = 'postgresql' }
            '2' { $mode = 'sqlite' }
            default { throw 'Choose either 1 or 2. No database was changed.' }
        }
    }
    if ($mode -notin @('postgresql','sqlite')) { throw 'Invalid configuration. Run Start.cmd -Configure.' }

    $python = Join-Path $root '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $python)) {
        Write-Host 'Creating Python virtual environment...' -ForegroundColor Cyan
        $py = Find-Program 'py.exe'
        if ($py) {
            # Prefer the same Python version as the documented Windows setup.
            $has312 = $false
            try {
                & $py -3.12 -c "import sys" 2>$null
                $has312 = ($LASTEXITCODE -eq 0)
            } catch { $has312 = $false }
            if ($has312) { Run-Native $py @('-3.12','-m','venv','.venv') }
            else { Run-Native $py @('-3.11','-m','venv','.venv') }
        } else {
            $systemPython = Find-Program 'python.exe'
            if (-not $systemPython) { throw 'Install Python 3.11 or 3.12 first.' }
            Run-Native $systemPython @('-c','import sys; assert sys.version_info[:2] in ((3,11),(3,12))')
            Run-Native $systemPython @('-m','venv','.venv')
        }
        Write-State 'python.hash' ''
    }

    $pythonHash = Get-Fingerprint @('requirements.txt')
    if ((Read-State 'python.hash') -ne $pythonHash) {
        Write-Host 'Installing Python dependencies...' -ForegroundColor Cyan
        Run-Native $python @('-m','pip','install','-r','requirements.txt')
        Write-State 'python.hash' $pythonHash
    }

    $npm = Find-Program 'npm.cmd' @("$env:ProgramFiles\nodejs\npm.cmd")
    if (-not $npm) { throw 'Install Node.js 22 LTS (with npm) first.' }
    $npmHash = Get-Fingerprint @('frontend\package.json')
    if (-not (Test-Path 'frontend\node_modules\vite') -or (Read-State 'npm.hash') -ne $npmHash) {
        Write-Host 'Installing frontend dependencies...' -ForegroundColor Cyan
        Run-Native $npm @('--prefix','frontend','install')
        Write-State 'npm.hash' $npmHash
        Write-State 'frontend.hash' ''
    }
    $inputs = @('frontend\index.html','frontend\package.json','frontend\tsconfig.json','frontend\vite.config.mjs')
    $inputs += @(Get-ChildItem -LiteralPath 'frontend\src' -Recurse -File | ForEach-Object { $_.FullName })
    $frontendHash = Get-Fingerprint $inputs
    if (-not (Test-Path 'frontend\dist\index.html') -or (Read-State 'frontend.hash') -ne $frontendHash) {
        Write-Host 'Building frontend...' -ForegroundColor Cyan
        Run-Native $npm @('--prefix','frontend','run','build')
        Write-State 'frontend.hash' $frontendHash
    }

    if ($mode -eq 'postgresql') {
        $passwordPath = Join-Path $state 'postgres-password.xml'
        $password = $null
        if (-not $Configure -and (Test-Path -LiteralPath $passwordPath)) {
            try { $password = Import-Clixml -LiteralPath $passwordPath }
            catch { throw 'Cannot read the saved Windows credential. Run Start.cmd -Configure.' }
            if ($password -isnot [Security.SecureString]) { throw 'Invalid saved credential. Run Start.cmd -Configure.' }
        }
        if (-not $password) {
            Write-Host 'Enter the existing PostgreSQL password from setup (not your app login password).'
            Write-Host 'For a new database, choose a strong new password.'
            $password = Read-Host 'PostgreSQL password' -AsSecureString
        }
        if ($password.Length -eq 0) { throw 'A PostgreSQL password is required.' }
        Start-Database $python $password
        # Windows DPAPI encrypts SecureString for this Windows user on this computer.
        $password | Export-Clixml -LiteralPath $passwordPath
    } else {
        Remove-Item Env:DATABASE_URL -ErrorAction SilentlyContinue
    }
    Write-State 'database.txt' $mode

    if (-not $env:ENABLE_OLLAMA) { $env:ENABLE_OLLAMA = 'auto' }
    if (-not $env:OLLAMA_URL -and $env:ENABLE_OLLAMA -notin @('0','false','off')) {
        if (-not (Test-Http 'http://localhost:11434/api/tags')) {
            $ollama = Find-Program 'ollama.exe' @("$env:LOCALAPPDATA\Programs\Ollama\ollama.exe")
            if ($ollama) {
                Write-Host 'Starting Ollama...' -ForegroundColor Cyan
                Start-Process -FilePath $ollama -ArgumentList 'serve' -WindowStyle Hidden | Out-Null
                for ($i = 0; $i -lt 10; $i++) {
                    if (Test-Http 'http://localhost:11434/api/tags') { break }
                    Start-Sleep -Seconds 1
                }
            } else {
                Write-Warning 'Ollama is not installed. Search-only mode is available.'
            }
        }
    }
    Write-Host "Starting application with $mode..." -ForegroundColor Cyan
    $server = Start-Process -FilePath $python -ArgumentList @('-m','uvicorn','app.main:app','--host','127.0.0.1','--port','8000') -NoNewWindow -PassThru
    $health = $null
    $deadline = (Get-Date).AddSeconds(90)
    while ((Get-Date) -lt $deadline) {
        if ($server.HasExited) { throw 'The server exited. See the error above.' }
        $health = Test-Http 'http://127.0.0.1:8000/api/health'
        if ($health -and $health.status -eq 'ok') { break }
        Start-Sleep -Seconds 1
    }
    if (-not $health -or $health.database -ne $mode) { throw 'Application did not start with the expected database.' }
    if (-not $health.ai.chat_ready) { Write-Warning $health.ai.message }
    Write-Host 'Ready: http://localhost:8000' -ForegroundColor Green
    Start-Process 'http://localhost:8000'
    $server.WaitForExit()
    if ($server.ExitCode -ne 0) { throw "Server exited with code $($server.ExitCode)." }
} catch {
    Write-Host $_.Exception.Message -ForegroundColor Red
    exit 1
} finally {
    if ($server -and -not $server.HasExited) { Stop-Process -Id $server.Id -ErrorAction SilentlyContinue }
    Remove-Item Env:POSTGRES_PASSWORD -ErrorAction SilentlyContinue
    Remove-Item Env:DATABASE_URL -ErrorAction SilentlyContinue
}
