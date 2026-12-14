[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
$sshKey = if ($env:SUNSETTRACKER_SSH_KEY) {
    $env:SUNSETTRACKER_SSH_KEY
} else {
    Join-Path $HOME ".ssh/id_ed25519"
}
Get-Command docker, ollama -ErrorAction Stop | Out-Null

function Test-Docker {
    try {
        docker info 2>$null | Out-Null
        return $LASTEXITCODE -eq 0
    } catch {
        return $false
    }
}

function Find-AvailablePort([string]$Service, [int]$Preferred) {
    for ($port = $Preferred; $port -lt $Preferred + 20; $port++) {
        $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, $port)
        try {
            $listener.ExclusiveAddressUse = $true
            $listener.Start()
            return $port
        } catch [System.Net.Sockets.SocketException] {
            if ($_.Exception.SocketErrorCode -notin @("AddressAlreadyInUse", "AccessDenied")) { throw }
        } finally {
            $listener.Stop()
        }
    }
    throw "No free loopback port for $Service near $Preferred. Free a port and try again."
}

function Test-Ollama([int]$Port) {
    try {
        $version = Invoke-RestMethod -Uri "http://127.0.0.1:${Port}/api/version" -TimeoutSec 2
        return ($version.version -is [string] -and $version.version.Length -gt 0)
    } catch {
        return $false
    }
}

function Wait-Ready([scriptblock]$Probe, [string]$Service) {
    for ($attempt = 0; $attempt -lt 60; $attempt++) {
        if (& $Probe) { return }
        Start-Sleep -Seconds 1
    }
    throw "$Service did not become ready."
}

if (-not (Test-Docker)) {
    $desktop = Join-Path $env:ProgramFiles "Docker\Docker\Docker Desktop.exe"
    if (-not (Test-Path -LiteralPath $desktop)) { throw "Start Docker Desktop first. See SETUP.md." }
    Start-Process -FilePath $desktop
    Wait-Ready { Test-Docker } "Docker"
}
docker compose version | Out-Null
if ($LASTEXITCODE -ne 0) { throw "Docker Compose is required. See SETUP.md." }

$previous = @{
    OLLAMA_HOST = $env:OLLAMA_HOST
    LLM_NAME = $env:LLM_NAME
    TESTER_FRONTEND_PORT = $env:TESTER_FRONTEND_PORT
    TESTER_BACKEND_PORT = $env:TESTER_BACKEND_PORT
    TESTER_OLLAMA_PORT = $env:TESTER_OLLAMA_PORT
    SUNSETTRACKER_UID = $env:SUNSETTRACKER_UID
    SUNSETTRACKER_GID = $env:SUNSETTRACKER_GID
    SUNSETTRACKER_SSH_AUTH_SOCK = $env:SUNSETTRACKER_SSH_AUTH_SOCK
}
$compose = @("compose", "--project-name", "sunsettracker-tester-$PID", "-f", "docker-compose.tester.yml")
$ollamaProcess = $null
$composeStarted = $false
Push-Location $PSScriptRoot
try {
    $env:TESTER_FRONTEND_PORT = Find-AvailablePort "frontend" 3000
    $env:TESTER_BACKEND_PORT = Find-AvailablePort "backend" 8000
    $env:SUNSETTRACKER_UID = if ($env:SUNSETTRACKER_UID -match '^\d+$') { $env:SUNSETTRACKER_UID } else { "1000" }
    $env:SUNSETTRACKER_GID = if ($env:SUNSETTRACKER_GID -match '^\d+$') { $env:SUNSETTRACKER_GID } else { "1000" }
    $env:SUNSETTRACKER_SSH_AUTH_SOCK = "/run/host-services/ssh-auth.sock"

    Get-Command ssh-add -ErrorAction Stop | Out-Null
    ssh-add -l 2>$null | Out-Null
    $hasSshIdentity = $LASTEXITCODE -eq 0
    if ($env:SUNSETTRACKER_SSH_KEY -or -not $hasSshIdentity) {
        $sshAgent = Get-Service ssh-agent -ErrorAction Stop
        if ($sshAgent.Status -ne "Running") {
            try {
                Start-Service ssh-agent -ErrorAction Stop
            } catch {
                throw "Start the Windows OpenSSH Authentication Agent service, then retry. See SETUP.md."
            }
        }
        if (-not (Test-Path -LiteralPath $sshKey -PathType Leaf)) {
            throw "GitHub SSH key not found at $sshKey. Set SUNSETTRACKER_SSH_KEY or load a key into ssh-agent."
        }
        $sshKey = (Resolve-Path -LiteralPath $sshKey).Path
        ssh-add $sshKey
        if ($LASTEXITCODE -ne 0) { throw "Could not load the GitHub SSH key into ssh-agent." }
    }
    ssh-add -l 2>$null | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "No SSH identities are loaded. Add a GitHub key with ssh-add and retry." }

    $reuseOllama = Test-Ollama 11434
    $ollamaPort = if ($reuseOllama) { 11434 } else { Find-AvailablePort "Ollama" 11434 }
    $env:TESTER_OLLAMA_PORT = $ollamaPort
    $env:OLLAMA_HOST = "127.0.0.1:$ollamaPort"
    if ($reuseOllama) {
        Write-Host "Reusing Ollama on $env:OLLAMA_HOST."
    } else {
        Write-Host "Starting Ollama on $env:OLLAMA_HOST."
        $ollamaProcess = Start-Process -FilePath "ollama" -ArgumentList "serve" -NoNewWindow -PassThru
        Wait-Ready { Test-Ollama $ollamaPort } "Ollama on $env:OLLAMA_HOST"
    }
    if (-not $env:LLM_NAME) { $env:LLM_NAME = "qwen3.5:2b" }
    try {
        $modelRequest = @{ model = $env:LLM_NAME } | ConvertTo-Json -Compress
        Invoke-RestMethod -Uri "http://127.0.0.1:${ollamaPort}/api/show" -Method Post -TimeoutSec 5 `
            -ContentType "application/json" -Body $modelRequest | Out-Null
    } catch {
        ollama pull $env:LLM_NAME
        if ($LASTEXITCODE -ne 0) { throw "Could not pull $env:LLM_NAME." }
    }

    Write-Host "Importing step-06 from Git."
    $pullOptions = @()
    if (-not $env:SUNSETTRACKER_BACKEND_IMAGE -and -not $env:SUNSETTRACKER_FRONTEND_IMAGE) {
        $pullOptions = @("--pull", "always")
    }
    docker volume create sunsettracker-reference-checkout | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Could not create the reference checkout volume." }
    $composeStarted = $true
    docker @compose up --no-build @pullOptions -d --wait neo4j
    if ($LASTEXITCODE -ne 0) { throw "Neo4j did not become ready." }
    docker @compose run --rm --no-deps @pullOptions ingestion
    if ($LASTEXITCODE -ne 0) { throw "Reference ingestion failed. See the Compose logs above." }
    docker @compose run --rm --no-deps volume-init
    if ($LASTEXITCODE -ne 0) { throw "Could not prepare writable ingestion volumes." }
    docker @compose up --no-build @pullOptions -d --wait backend frontend
    if ($LASTEXITCODE -ne 0) {
        docker @compose logs backend frontend
        throw "Tester startup failed. See the Compose logs above."
    }
    Write-Host "Open http://127.0.0.1:$env:TESTER_FRONTEND_PORT. API: http://127.0.0.1:$env:TESTER_BACKEND_PORT. Press Ctrl+C to stop."
    docker @compose logs --follow backend frontend
    if ($LASTEXITCODE -ne 0) { throw "Could not follow tester logs." }
} finally {
    try {
        if ($composeStarted) { docker @compose down --volumes }
    } finally {
        if ($ollamaProcess) { Stop-Process -InputObject $ollamaProcess -ErrorAction SilentlyContinue }
        foreach ($entry in $previous.GetEnumerator()) {
            [Environment]::SetEnvironmentVariable($entry.Key, $entry.Value)
        }
        Pop-Location
    }
}
