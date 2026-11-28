param([string]$ArduinoCli = 'arduino-cli', [int]$Jobs = 8)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$build = Join-Path $root '.build'
$deps = Join-Path $build 'panel-deps'
$output = Join-Path $build 'panel-output'
$release = Join-Path $root 'release'
$archive = Join-Path $build 'GFX_Library_for_Arduino-1.6.4.zip'
$hash = '08D5705B79484E345FEC1F3B521AA9EDB61639CE3A2465BADBA8B0AA75F04F6F'
$gfx = Join-Path $deps 'GFX_Library_for_Arduino-1.6.4'
$subset = Join-Path $deps 'PanelGraphics'
New-Item -ItemType Directory -Force $deps,$output,$release | Out-Null
if (!(Test-Path -LiteralPath $archive)) {
    Invoke-WebRequest -Uri 'https://downloads.arduino.cc/libraries/github.com/moononournation/GFX_Library_for_Arduino-1.6.4.zip' -OutFile $archive
}
if ((Get-FileHash $archive -Algorithm SHA256).Hash -ne $hash) { throw 'Arduino GFX archive checksum mismatch' }
Expand-Archive -LiteralPath $archive -DestinationPath $deps -Force

# Compile the QSPI bus and the two panel drivers used on this board. The full
# 1.6.4 package also ships unrelated 1-bit SPI drivers for an older core API.
$files = @('library.properties','license.txt','src/gfxfont.h','src/YCbCr2RGB.h','src/font/glcdfont.h')
foreach ($module in 'Arduino_G','Arduino_DataBus','Arduino_GFX','Arduino_OLED','Arduino_TFT',
                    'databus/Arduino_ESP32QSPI','display/Arduino_SH8601','display/Arduino_CO5300') {
    $files += "src/$module.cpp","src/$module.h"
}
foreach ($file in $files) {
    $target = Join-Path $subset $file
    $source = Join-Path $gfx $file
    if ((Test-Path -LiteralPath $target) -and
        (Get-FileHash -LiteralPath $source).Hash -eq (Get-FileHash -LiteralPath $target).Hash) { continue }
    New-Item -ItemType Directory -Force (Split-Path -Parent $target) | Out-Null
    Copy-Item -LiteralPath $source -Destination $target -Force
}

$board = 'esp32:esp32:esp32s3:FlashMode=qio,FlashSize=16M,PartitionScheme=app3M_fat9M_16MB,PSRAM=opi,USBMode=default,CDCOnBoot=default'
# Assertion and log messages in the compiled core use __FILE__. Keep their
# relative source names useful without distributing workstation paths.
$prefixMaps = @(
    ('"-ffile-prefix-map=' + $root + '=project"')
    '"-ffile-prefix-map={runtime.platform.path}=arduino-esp32"'
    '"-ffile-prefix-map={compiler.sdk.path}=esp-idf"'
) -join ' '
$compileFlags = @('--build-property', "compiler.c.extra_flags=$prefixMaps",
                  '--build-property', "compiler.cpp.extra_flags=$prefixMaps")
& $ArduinoCli compile -j $Jobs --fqbn $board @compileFlags --library $subset --build-path (Join-Path $build 'panel-compile') --output-dir $output (Join-Path $PSScriptRoot 'DeskPanel')
if ($LASTEXITCODE) { throw "Arduino compilation failed ($LASTEXITCODE)" }
# The Arduino partition map places this sketch at 0x10000. Preserve the
# exact merged image up to its end, omitting the trailing 0xff padding.
$merged = [IO.File]::ReadAllBytes((Join-Path $output 'DeskPanel.ino.merged.bin'))
$app = [IO.File]::ReadAllBytes((Join-Path $output 'DeskPanel.ino.bin'))
if (($merged.Length -lt 0x10000 + $app.Length) -or $merged[0] -ne 0xE9) { throw 'Unexpected merged image layout' }
$digest = [Security.Cryptography.SHA256]::Create()
try {
    $expected = [Convert]::ToBase64String($digest.ComputeHash($app))
    $actual = [Convert]::ToBase64String($digest.ComputeHash($merged, 0x10000, $app.Length))
    if ($actual -ne $expected) { throw 'Application image does not match offset 0x10000' }
} finally { $digest.Dispose() }
$image = Join-Path $release 'desk-panel-esp32s3.bin'
$stream = [IO.File]::Create($image)
try { $stream.Write($merged, 0, 0x10000 + $app.Length) } finally { $stream.Dispose() }
Get-FileHash -Algorithm SHA256 -LiteralPath $image
$licenseDir = Join-Path $release 'licenses'
New-Item -ItemType Directory -Force $licenseDir | Out-Null
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'licenses/NotoSansSC-OFL.txt') -Destination $licenseDir
