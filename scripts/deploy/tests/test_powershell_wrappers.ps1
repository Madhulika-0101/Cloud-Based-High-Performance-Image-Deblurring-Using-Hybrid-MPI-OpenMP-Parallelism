# ==============================================================================
# Phase 7.3.1 — Isolated PowerShell 5.1 Static & Helper Unit Tests
#
# Tests deploy_phase7_3_1.ps1 and rollback_phase7_3_1.ps1 locally WITHOUT
# ever invoking ssh.exe, scp.exe, curl.exe, or connecting to EC2.
# ==============================================================================

$ErrorActionPreference = 'Stop'

$PhaseDir = Split-Path -Path $PSScriptRoot -Parent
$DeployPs1 = Join-Path $PhaseDir "deploy_phase7_3_1.ps1"
$RollbackPs1 = Join-Path $PhaseDir "rollback_phase7_3_1.ps1"

$Passed = 0
$Failed = 0

function Assert-Test {
    param(
        [string]$Name,
        [scriptblock]$Body
    )
    try {
        & $Body
        Write-Host "PASS: $Name"
        $script:Passed++
    } catch {
        Write-Host "FAIL: $Name -> $($_.Exception.Message)"
        $script:Failed++
    }
}

# 1. Strict PS 5.1 AST syntax validation
foreach ($scriptPath in @($DeployPs1, $RollbackPs1)) {
    $leaf = Split-Path -Leaf $scriptPath
    Assert-Test "PS5.1 AST parse ($leaf)" {
        $tokens = $null; $errors = $null
        $ast = [System.Management.Automation.Language.Parser]::ParseFile($scriptPath, [ref]$tokens, [ref]$errors)
        if ($errors -and $errors.Count -gt 0) {
            throw "Parse errors: $($errors -join '; ')"
        }
        if ($null -eq $ast) { throw "Null AST" }
    }
}

# 2. Extract and load pure helper functions from deploy_phase7_3_1.ps1 via AST (never runs main body!)
$tokens = $null; $errors = $null
$deployAst = [System.Management.Automation.Language.Parser]::ParseFile($DeployPs1, [ref]$tokens, [ref]$errors)
$funcDefs = $deployAst.FindAll({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] }, $true)
foreach ($fn in $funcDefs) {
    if ($fn.Name -in @("Assert-SafeHostSpec", "Assert-SafeBaseUrl", "Assert-DeployTimestamp", "ConvertTo-PosixSingleQuoted", "New-ExclusiveTempDir", "Remove-SafeTempDir")) {
        Invoke-Expression $fn.Extent.Text
    }
}

Assert-Test "Assert-SafeHostSpec accepts valid ubuntu@13.238.195.73" {
    Assert-SafeHostSpec -HostSpec "ubuntu@13.238.195.73"
}

Assert-Test "Assert-SafeHostSpec rejects SSH option injection (-oProxyCommand=...)" {
    $threw = $false
    try { Assert-SafeHostSpec -HostSpec "-oProxyCommand=evil@host" } catch { $threw = $true }
    if (-not $threw) { throw "Did not reject SSH option injection" }
}

Assert-Test "Assert-SafeHostSpec rejects shell metacharacters" {
    $threw = $false
    try { Assert-SafeHostSpec -HostSpec 'ubuntu@1.2.3.4;id' } catch { $threw = $true }
    if (-not $threw) { throw "Did not reject shell metacharacter in host" }
}

Assert-Test "Assert-SafeBaseUrl accepts valid http URL and rejects command injection" {
    Assert-SafeBaseUrl -Url "http://13.238.195.73"
    $threw = $false
    try { Assert-SafeBaseUrl -Url "http://13.238.195.73/api?x=1;whoami" } catch { $threw = $true }
    if (-not $threw) { throw "Did not reject malicious URL" }
}

Assert-Test "Assert-DeployTimestamp accepts valid YYYYMMDD_HHMMSS and rejects invalid dates" {
    Assert-DeployTimestamp -Ts "20261202_150000"
    foreach ($bad in @("20261202", "20269999_150000", "20261202_150000;id", "../evil")) {
        $threw = $false
        try { Assert-DeployTimestamp -Ts $bad } catch { $threw = $true }
        if (-not $threw) { throw "Did not reject bad timestamp: $bad" }
    }
}

Assert-Test "ConvertTo-PosixSingleQuoted safely escapes single quotes" {
    $q = ConvertTo-PosixSingleQuoted -Value "a'b"
    if ($q -ne "'a'" + '"' + "'" + '"' + "'b'") {
        throw "Unexpected quoting result: $q"
    }
}

Assert-Test "New-ExclusiveTempDir and Remove-SafeTempDir enforce TEMP containment" {
    $d = New-ExclusiveTempDir -Prefix "phase731_ps_test"
    try {
        if (-not (Test-Path -LiteralPath $d -PathType Container)) { throw "Temp dir not created" }
    } finally {
        Remove-SafeTempDir -DirPath $d
    }
    if (Test-Path -LiteralPath $d) { throw "Temp dir not removed" }

    $threw = $false
    try { Remove-SafeTempDir -DirPath "C:\Windows" } catch { $threw = $true }
    if (-not $threw) { throw "Remove-SafeTempDir did not refuse path outside TEMP" }
}

Assert-Test "No private key printing or credential leakage in PS wrappers" {
    foreach ($p in @($DeployPs1, $RollbackPs1)) {
        $txt = [System.IO.File]::ReadAllText($p)
        if ($txt -match 'Get-Content.*KeyPath|Write-Host.*\$KeyPath|Write-Output.*\$KeyPath') {
            throw "Potential KeyPath logging in $p"
        }
    }
}

Write-Host "=== PowerShell Wrapper Test Summary: Passed=$Passed, Failed=$Failed ==="
if ($Failed -ne 0) { exit 1 }
exit 0
