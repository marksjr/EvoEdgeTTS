$ErrorActionPreference = "Stop"

# Enforce TLS 1.2 / TLS 1.3 for downloads on Windows PowerShell 5.1
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 -bor [Net.SecurityProtocolType]::Tls13

function Download-File {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Url,
        [Parameter(Mandatory = $true)]
        [string]$Destination,
        [string]$ExpectedSha256 = ""
    )

    if (Test-Path $Destination) {
        Remove-Item -Force $Destination
    }

    $curlExe = Get-Command curl.exe -ErrorAction SilentlyContinue
    if ($curlExe) {
        & $curlExe.Source -L --fail --retry 3 --connect-timeout 20 -o $Destination $Url
        if (-not (($LASTEXITCODE -eq 0) -and (Test-Path $Destination) -and ((Get-Item $Destination).Length -gt 0))) {
            if (Test-Path $Destination) {
                Remove-Item -Force $Destination
            }
        }
    }

    if (-not (Test-Path $Destination)) {
        Invoke-WebRequest -Uri $Url -OutFile $Destination -UseBasicParsing
        if (-not (Test-Path $Destination)) {
            throw "Failed to download file from $Url to $Destination"
        }
    }

    if ($ExpectedSha256 -ne "") {
        $actual = (Get-FileHash -Path $Destination -Algorithm SHA256).Hash.ToLower()
        if ($actual -ne $ExpectedSha256.ToLower()) {
            Remove-Item -Force $Destination
            throw "SHA256 verification failed for $Url (expected $ExpectedSha256, got $actual)."
        }
        Write-Host "[OK] SHA256 verified for $Destination"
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
    $pySha256 = "009d6bf7e3b2ddca3d784fa09f90fe54336d5b60f0e0f305c37f400bf83cfd3b"
    $pyZip = Join-Path $root "python.zip"

    Download-File -Url $pyUrl -Destination $pyZip -ExpectedSha256 $pySha256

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
        # Write without a BOM: Windows PowerShell 5.1 -Encoding UTF8 adds one,
        # and a BOM glued to the first line of python311._pth corrupts the
        # stdlib path (Fatal: No module named 'encodings').
        [System.IO.File]::WriteAllLines($pthFile, [string[]]$newLines, (New-Object System.Text.UTF8Encoding $false))
    }

    $sitePkgDir = Join-Path $envDir "Lib\site-packages"
    if (-not (Test-Path $sitePkgDir)) {
        New-Item -ItemType Directory -Path $sitePkgDir -Force | Out-Null
    }

    # Sanity check: the embeddable Python must boot with the patched python311._pth.
    $pythonExe = Join-Path $envDir "python.exe"
    & $pythonExe -c "import sys; sys.stdout.write(sys.version)" | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "Portable Python failed to start. The python311._pth patch may be corrupted."
    }
    Write-Host "[OK] Portable Python boots correctly."

    Write-Host "[INFO] Downloading and installing pip..."
    $getPip = Join-Path $envDir "get-pip.py"
    Download-File -Url "https://bootstrap.pypa.io/get-pip.py" -Destination $getPip

    $pythonExe = Join-Path $envDir "python.exe"
    & $pythonExe $getPip --no-warn-script-location
    if ($LASTEXITCODE -ne 0) {
        throw "pip bootstrap failed (get-pip.py)."
    }
    if (Test-Path $getPip) {
        Remove-Item -Force $getPip
    }

    Write-Host "[INFO] Installing dependencies (requirements.txt)..."
    & $pythonExe -m pip install --no-cache-dir -r requirements.txt --no-warn-script-location
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to install Python dependencies from requirements.txt."
    }
}

# 2. Setup FFmpeg
if (-not (Test-Path (Join-Path $binDir "ffmpeg.exe"))) {
    Write-Host "[INFO] Downloading FFmpeg for WAV file support..."
    # Pinned to immutable, versioned releases with a published SHA256.
    # Both URLs serve byte-identical files (hash cross-verified against the
    # gyan.dev sidecar and the GitHub release asset digest).
    # When upgrading FFmpeg, update the URLs and the hash.
    $ffmpegSources = @(
        @{
            Url = "https://github.com/GyanD/codexffmpeg/releases/download/9.1/ffmpeg-9.1-essentials_build.zip"
            Sha256 = "b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd"
        },
        @{
            Url = "https://www.gyan.dev/ffmpeg/builds/packages/ffmpeg-9.1-essentials_build.zip"
            Sha256 = "b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd"
        }
    )
    $ffmpegZip = Join-Path $root "ffmpeg.zip"
    $downloadSuccess = $false

    foreach ($source in $ffmpegSources) {
        try {
            Write-Host "[INFO] Attempting download from $($source.Url)..."
            Download-File -Url $source.Url -Destination $ffmpegZip -ExpectedSha256 $source.Sha256
            if ((Test-Path $ffmpegZip) -and ((Get-Item $ffmpegZip).Length -gt 1000000)) {
                $downloadSuccess = $true
                break
            }
        } catch {
            Write-Host "[WARN] Download failed from $($source.Url): $_"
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

