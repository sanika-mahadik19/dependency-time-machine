Write-Host "Checking Dependency Time Machine dev prerequisites..."
foreach ($cmd in @("python", "node", "npm", "git")) {
    if (Get-Command $cmd -ErrorAction SilentlyContinue) {
        Write-Host "[OK] $cmd found"
    } else {
        Write-Warning "[MISSING] $cmd not found in PATH"
    }
}
if (Get-Command docker -ErrorAction SilentlyContinue) {
    Write-Host "[OK] docker found"
} else {
    Write-Warning "[MISSING] docker not found (required for Postgres/Redis Compose & sandbox execution)"
}
if (-not (Test-Path ".env") -and (Test-Path ".env.example")) {
    Copy-Item ".env.example" ".env"
    Write-Host "Created .env from .env.example"
}
