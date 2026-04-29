# Build and push the simulation-planner Lambda image to ECR.
# Prereqs: AWS CLI, Docker, credentials with permission to push to this registry.
#
# Usage: .\push-simulation-planner.ps1

$ErrorActionPreference = 'Stop'

$Region = 'us-east-1'
$EcrRegistry = '905418307151.dkr.ecr.us-east-1.amazonaws.com'
$RepositoryName = 'crisis-response-swarm/lambda-images'
$ImageTag = 'simulation-planner2'
$Remote = "${EcrRegistry}/${RepositoryName}:${ImageTag}"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$InfraRoot = Split-Path -Parent $ScriptDir
$Context = Join-Path $InfraRoot 'lambdas\simulation_planner'

if (-not (Test-Path (Join-Path $Context 'Dockerfile'))) {
  Write-Error "Dockerfile not found at: $Context"
}

Write-Host "Region:   $Region"
Write-Host "Registry: $EcrRegistry"
Write-Host "Remote:   $Remote"
Write-Host "Context:  $Context"
Write-Host ""

# Authenticate Docker to ECR
aws ecr get-login-password --region $Region | docker login --username AWS --password-stdin $EcrRegistry
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

docker build -t $Remote $Context
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

docker push $Remote
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "Pushed: $Remote"
