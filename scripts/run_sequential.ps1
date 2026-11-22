param(
    [int]$Limit = 10,
    [string]$Device = "cpu"
)

Write-Host "=============================================" -ForegroundColor Cyan
Write-Host "Running Mode A: Sequential (Baseline)" -ForegroundColor Cyan
Write-Host "Processes: 1 | OpenMP Threads: 1 | Device: $Device" -ForegroundColor Cyan
Write-Host "=============================================" -ForegroundColor Cyan

$env:OMP_NUM_THREADS = "1"
$env:OMP_DYNAMIC = "FALSE"
$env:MKL_NUM_THREADS = "1"
$env:NUMEXPR_NUM_THREADS = "1"

python -m src.main --mode sequential --limit $Limit --device $Device
