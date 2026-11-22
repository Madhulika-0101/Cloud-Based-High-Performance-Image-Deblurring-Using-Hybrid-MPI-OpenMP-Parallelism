param(
    [int]$Processes = 2,
    [int]$Threads = 2,
    [int]$Limit = 10,
    [string]$Device = "cpu"
)

Write-Host "=============================================" -ForegroundColor Cyan
Write-Host "Running Mode D: Hybrid MPI + OpenMP" -ForegroundColor Cyan
Write-Host "Processes: $Processes | OpenMP Threads: $Threads | Device: $Device" -ForegroundColor Cyan
Write-Host "=============================================" -ForegroundColor Cyan

$env:OMP_NUM_THREADS = "$Threads"
$env:OMP_DYNAMIC = "FALSE"
$env:OMP_PROC_BIND = "TRUE"

mpiexec -n $Processes python -m src.main --mode hybrid --processes $Processes --threads $Threads --limit $Limit --device $Device
