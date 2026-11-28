[CmdletBinding(DefaultParameterSetName='Build')]
param(
    [Parameter(ParameterSetName='Build')][string]$Python = "$PSScriptRoot\.venv\Scripts\python.exe",
    [Parameter(ParameterSetName='Build')][ValidatePattern('^[0-9a-fA-F]{40}$')][string]$SigningThumbprint,
    [Parameter(ParameterSetName='Build')][ValidateSet('CurrentUser','LocalMachine')][string]$SigningStore = 'CurrentUser',
    [Parameter(ParameterSetName='Build')][ValidatePattern('^https?://')][string]$TimestampUrl = 'http://timestamp.digicert.com',
    [Parameter(ParameterSetName='Build')][string]$SignToolPath,
    [Parameter(Mandatory,ParameterSetName='Verify')][string]$VerifySignedFile,
    [Parameter(ParameterSetName='Verify')][ValidatePattern('^[0-9a-fA-F]{40}$')][string]$ExpectedSignerThumbprint
)
$ErrorActionPreference = "Stop"

function Confirm-SignedFile([string]$File, [string]$Thumbprint) {
    $auth = Get-AuthenticodeSignature -LiteralPath $File
    if ($auth.Status -ne 'Valid' -or $auth.SignatureType -ne 'Authenticode' -or !$auth.TimeStamperCertificate) {
        throw "文件需要有效且带时间戳的 Authenticode 签名。Windows 验证结果为 $($auth.Status)。"
    }
    if ($Thumbprint -and $auth.SignerCertificate.Thumbprint -ne $Thumbprint) {
        throw "文件的签名证书与指定指纹不符。"
    }
    [pscustomobject]@{Signer=$auth.SignerCertificate.Subject; Thumbprint=$auth.SignerCertificate.Thumbprint
        SHA256=(Get-FileHash -LiteralPath $File -Algorithm SHA256).Hash}
}

if ($PSCmdlet.ParameterSetName -eq 'Verify') {
    Confirm-SignedFile $VerifySignedFile $ExpectedSignerThumbprint
    return
}

Push-Location -LiteralPath $PSScriptRoot
try {
    $dist = 'release'
    if ($SigningThumbprint) {
        $certificate = Get-Item -LiteralPath "Cert:\$SigningStore\My\$SigningThumbprint" -ErrorAction SilentlyContinue
        if (!$certificate -or !$certificate.HasPrivateKey) { throw "在 $SigningStore\My 中找不到指定的签名证书及其私钥。" }
        if (!$SignToolPath) {
            $tool = Get-Command signtool.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
            if (!$tool) { throw "请通过 -SignToolPath 指定 Windows SDK 中的 signtool.exe，或在 SDK 开发者终端运行。" }
            $SignToolPath = $tool.Source
        }
        $SignToolPath = (Get-Item -LiteralPath $SignToolPath).FullName
        $dist = '.build/signed-output'
    }
    $arch = & $Python -c "import platform;print(platform.machine().lower())"
    if ($arch -notin @('amd64','x86_64')) { throw "此 Windows 包使用 x64 WebView2，请使用 x64 Python 构建。" }
    $nativeDir = Join-Path $PSScriptRoot 'desktop/win64'
    $resources = @(
        '--add-data', "$PSScriptRoot/desktop/static;desktop/static"
        '--add-data', "$PSScriptRoot/desktop/QUOTA.md;desktop"
        '--add-data', "$nativeDir/LICENSE.txt;desktop/win64"
        '--add-data', "$nativeDir/NOTICE.txt;desktop/win64"
        '--add-binary', "$nativeDir/WebView2Loader.dll;desktop/win64"
    )
    & $Python -m PyInstaller --noconfirm --onefile --windowed --name PanelStudio --manifest "$nativeDir/PanelStudio.manifest" --icon "$PSScriptRoot/desktop/static/panel.ico" --distpath $dist --specpath .build --workpath .build/desktop --hidden-import pystray._win32 @resources "$PSScriptRoot/panel_studio.py"
    if ($LASTEXITCODE -ne 0) { throw "PanelStudio build failed" }
    if ($SigningThumbprint) {
        $staged = (Get-Item -LiteralPath "$dist/PanelStudio.exe").FullName
        $storeArgs = @('/s','My')
        if ($SigningStore -eq 'LocalMachine') { $storeArgs += '/sm' }
        & $SignToolPath sign /sha1 $SigningThumbprint @storeArgs /fd SHA256 /tr $TimestampUrl /td SHA256 $staged
        if ($LASTEXITCODE -ne 0) { throw "Authenticode 签名或时间戳失败。" }
        & $SignToolPath verify /pa /all /tw $staged
        if ($LASTEXITCODE -ne 0) { throw "Windows SDK 签名验证失败。" }
        Confirm-SignedFile $staged $SigningThumbprint
        $release = New-Item -ItemType Directory -Force -Path 'release'
        $final = Join-Path $release.FullName 'PanelStudio.exe'
        if ([IO.File]::Exists($final)) {
            [IO.File]::Replace($staged, $final, [System.Management.Automation.Language.NullString]::Value)
        } else {
            [IO.File]::Move($staged, $final)
        }
    }
    $packages = & $Python -c "import sysconfig; print(sysconfig.get_path('purelib'))"
    $pythonLicense = & $Python -c "import pathlib,sys; print(pathlib.Path(sys.base_prefix) / 'LICENSE.txt')"
    $licenses = Join-Path $PSScriptRoot "release/licenses"
    New-Item -ItemType Directory -Force -Path $licenses | Out-Null
    Copy-Item -LiteralPath $pythonLicense -Destination "$licenses/Python.txt"
    Copy-Item -LiteralPath "$PSScriptRoot/desktop/static/fonts/NotoSansSC-OFL.txt" -Destination "$licenses/NotoSansSC-OFL.txt"
    foreach ($name in @("psutil","pillow","pyinstaller","pyserial","pystray","six")) {
        $dist = Get-ChildItem -LiteralPath $packages -Directory -Filter "$name-*.dist-info" | Select-Object -First 1
        $license = Get-ChildItem -LiteralPath $dist.FullName -File -Recurse | Where-Object Name -Match '^(LICENSE|COPYING)(\.txt)?$' | Select-Object -First 1
        if ($license) { Copy-Item -LiteralPath $license.FullName -Destination "$licenses/$name.txt" }
    }
    $trayDist = Get-ChildItem -LiteralPath $packages -Directory -Filter 'pystray-*.dist-info' | Select-Object -First 1
    Copy-Item -LiteralPath (Join-Path $trayDist.FullName 'COPYING.LGPL') -Destination "$licenses/pystray-LGPL.txt"
    Copy-Item -LiteralPath "$nativeDir/LICENSE.txt" -Destination "$licenses/WebView2-SDK.txt"
    Copy-Item -LiteralPath "$nativeDir/NOTICE.txt" -Destination "$licenses/WebView2-NOTICE.txt"
} finally {
    Pop-Location
}
