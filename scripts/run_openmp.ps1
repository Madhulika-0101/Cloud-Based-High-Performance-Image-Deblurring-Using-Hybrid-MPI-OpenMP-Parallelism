param(
    [int]$Threads = 4,
    [int]$Limit = 10,
    [string]$Device = "cpu"
)

Write-Host "=============================================" -ForegroundColor Cyan
Write-Host "Running Mode C: OpenMP-Only" -ForegroundColor Cyan
Write-Host "Processes: 1 | OpenMP Threads: $Threads | Device: $Device" -ForegroundColor Cyan
Write-Host "=============================================" -ForegroundColor Cyan

$env:OMP_NUM_THREADS = "$Threads"
$env:OMP_DYNAMIC = "FALSE"
$env:OMP_PROC_BIND = "TRUE"

python -m src.main --mode openmp --threads $Threads --limit $Limit --device $Device
