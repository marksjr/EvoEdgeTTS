$ErrorActionPreference = "Stop"

# Enforce TLS 1.2 / TLS 1.3 for downloads on Windows PowerShell 5.1
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 -bor [Net.SecurityProtocolType]::Tls13

function Download-File {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Url,
        [Parameter(Mandatory = $true)]
        [string]$Destination
    )

    if (Test-Path $Destination) {
        Remove-Item -Force $Destination
    }

    $curlExe = Get-Command curl.exe -ErrorAction SilentlyContinue
    if ($curlExe) {
        & $curlExe.Source -L --fail --retry 3 --connect-timeout 20 -o $Destination $Url
        if (($LASTEXITCODE -eq 0) -and (Test-Path $Destination)) {
            $item = Get-Item $Destination
            if ($item.Length -gt 0) {
                return
            }
        }
        if (Test-Path $Destination) {
            Remove-Item -Force $Destination
        }
    }

    Invoke-WebRequest -Uri $Url -OutFile $Destination -UseBasicParsing
    if (-not (Test-Path $Destination)) {
        throw "Failed to download file from $Url to $Destination"
    }
}

# Get root directory
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $root

$envDir = Join-Path $root "env"
$binDir = Join-Path $root "bin"
$outDir = Join-Path $root "output"

if (-not (Test-Path $binDir)) {
    New-Item -ItemType Directory -Path $binDir | Out-Null
}
if (-not (Test-Path $outDir)) {
    New-Item -ItemType Directory -Path $outDir | Out-Null
}

# 1. Setup Portable Python (Embeddable)
if (-not (Test-Path (Join-Path $envDir "python.exe"))) {
    Write-Host "[INFO] Downloading Portable Python (Embeddable 3.11)..."
    $pyUrl = "https://www.python.org/ftp/python/3.11.9/python-3.11.9-embed-amd64.zip"
    $pyZip = Join-Path $root "python.zip"

    Download-File -Url $pyUrl -Destination $pyZip

    Write-Host "[INFO] Extracting Python..."
    Expand-Archive -Path $pyZip -DestinationPath $envDir -Force
    if (Test-Path $pyZip) {
        Remove-Item -Force $pyZip
    }

    # Enable third-party packages (site-packages) in python311._pth
    $pthFile = Join-Path $envDir "python311._pth"
    if (Test-Path $pthFile) {
        $pthLines = Get-Content $pthFile
        $newLines = @()
        $hasSitePackages = $false
        foreach ($line in $pthLines) {
            $cleaned = $line -replace '#\s*import site', 'import site'
            if ($cleaned -eq 'Lib\site-packages' -or $cleaned -eq 'site-packages') {
                $hasSitePackages = $true
            }
            $newLines += $cleaned
        }
        if (-not $hasSitePackages) {
            # Insert Lib\site-packages before import site
            $finalLines = @()
            foreach ($line in $newLines) {
                if ($line -eq 'import site') {
                    $finalLines += 'Lib\site-packages'
                }
                $finalLines += $line
            }
            $newLines = $finalLines
        }
        Set-Content -Path $pthFile -Value $newLines -Encoding UTF8
    }

    $sitePkgDir = Join-Path $envDir "Lib\site-packages"
    if (-not (Test-Path $sitePkgDir)) {
        New-Item -ItemType Directory -Path $sitePkgDir -Force | Out-Null
    }

    Write-Host "[INFO] Downloading and installing pip..."
    $getPip = Join-Path $envDir "get-pip.py"
    Download-File -Url "https://bootstrap.pypa.io/get-pip.py" -Destination $getPip

    $pythonExe = Join-Path $envDir "python.exe"
    & $pythonExe $getPip --no-warn-script-location
    if (Test-Path $getPip) {
        Remove-Item -Force $getPip
    }

    Write-Host "[INFO] Installing dependencies (requirements.txt)..."
    & $pythonExe -m pip install --no-cache-dir -r requirements.txt --no-warn-script-location
}

# 2. Setup FFmpeg
if (-not (Test-Path (Join-Path $binDir "ffmpeg.exe"))) {
    Write-Host "[INFO] Downloading FFmpeg for WAV file support..."
    $ffmpegUrls = @(
        "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip",
        "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
    )
    $ffmpegZip = Join-Path $root "ffmpeg.zip"
    $downloadSuccess = $false

    foreach ($url in $ffmpegUrls) {
        try {
            Write-Host "[INFO] Attempting download from $url..."
            Download-File -Url $url -Destination $ffmpegZip
            if ((Test-Path $ffmpegZip) -and ((Get-Item $ffmpegZip).Length -gt 1000000)) {
                $downloadSuccess = $true
                break
            }
        } catch {
            Write-Host "[WARN] Download failed from ${url}: $_"
        }
    }

    if (-not $downloadSuccess) {
        throw "Could not download FFmpeg from any source."
    }

    Write-Host "[INFO] Extracting FFmpeg..."
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $zip = [System.IO.Compression.ZipFile]::OpenRead($ffmpegZip)
    try {
        $ffmpegEntry = $zip.Entries | Where-Object { $_.FullName -like "*ffmpeg.exe" } | Select-Object -First 1
        $ffprobeEntry = $zip.Entries | Where-Object { $_.FullName -like "*ffprobe.exe" } | Select-Object -First 1

        if ($ffmpegEntry) {
            [System.IO.Compression.ZipFileExtensions]::ExtractToFile($ffmpegEntry, (Join-Path $binDir "ffmpeg.exe"), $true)
            Write-Host "[OK] Extracted ffmpeg.exe"
        } else {
            Write-Warning "Could not find ffmpeg.exe in the zip file."
        }

        if ($ffprobeEntry) {
            [System.IO.Compression.ZipFileExtensions]::ExtractToFile($ffprobeEntry, (Join-Path $binDir "ffprobe.exe"), $true)
            Write-Host "[OK] Extracted ffprobe.exe"
        }
    } finally {
        $zip.Dispose()
        if (Test-Path $ffmpegZip) {
            Remove-Item -Force $ffmpegZip
        }
    }
}

Write-Host "[OK] Setup completed successfully!"

