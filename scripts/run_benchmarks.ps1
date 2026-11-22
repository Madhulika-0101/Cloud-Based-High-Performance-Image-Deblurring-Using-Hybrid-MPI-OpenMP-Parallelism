param(
    [int]$Limit = 50,
    [string]$Device = "cpu"
)

Write-Host "=============================================" -ForegroundColor Green
Write-Host "Executing Full Parallel Benchmarking Suite" -ForegroundColor Green
Write-Host "Image Limit: $Limit | Device: $Device" -ForegroundColor Green
Write-Host "=============================================" -ForegroundColor Green

python -m src.benchmarking.benchmark --config configs/benchmark.yaml --limit $Limit --device $Device
