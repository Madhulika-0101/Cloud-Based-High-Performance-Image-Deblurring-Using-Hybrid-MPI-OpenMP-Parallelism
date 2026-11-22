param(
    [int]$Processes = 2,
    [int]$Limit = 10,
    [string]$Device = "cpu"
)

Write-Host "=============================================" -ForegroundColor Cyan
Write-Host "Running Mode B: MPI-Only" -ForegroundColor Cyan
Write-Host "Processes: $Processes | OpenMP Threads: 1 | Device: $Device" -ForegroundColor Cyan
Write-Host "=============================================" -ForegroundColor Cyan

$env:OMP_NUM_THREADS = "1"
$env:OMP_DYNAMIC = "FALSE"
$env:MKL_NUM_THREADS = "1"

mpiexec -n $Processes python -m src.main --mode mpi --processes $Processes --limit $Limit --device $Device
