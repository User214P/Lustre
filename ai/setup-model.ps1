# Download the official rembg IS-Net general-use ONNX model.
# The downloaded model is verified before it is moved into the AI folder.
$ErrorActionPreference = "Stop"

$ModelName = "isnet-general-use.onnx"
$ModelUrl = "https://github.com/danielgatis/rembg/releases/download/v0.0.0/isnet-general-use.onnx"
$ExpectedSha256 = "60920e99c45464f2ba57bee2ad08c919a52bbf852739e96947fbb4358c0d964a"
$Destination = Join-Path $PSScriptRoot $ModelName
$Temporary = Join-Path $PSScriptRoot ($ModelName + ".download")

try {
    if (Test-Path $Destination) {
        $ExistingHash = (Get-FileHash -LiteralPath $Destination -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($ExistingHash -eq $ExpectedSha256) {
            Write-Host "IS-Net general-use model is already installed and verified."
            exit 0
        }
        Write-Warning "Existing model hash does not match; downloading a clean copy."
    }

    Write-Host "Downloading IS-Net general-use model (approximately 180 MB)..."
    Invoke-WebRequest -Uri $ModelUrl -OutFile $Temporary
    $ActualHash = (Get-FileHash -LiteralPath $Temporary -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($ActualHash -ne $ExpectedSha256) {
        throw "Model SHA-256 verification failed. The downloaded file will not be installed."
    }

    Move-Item -LiteralPath $Temporary -Destination $Destination -Force
    Write-Host "Model installed and SHA-256 verified: $Destination"
}
finally {
    if (Test-Path $Temporary) {
        Remove-Item -LiteralPath $Temporary -Force
    }
}
