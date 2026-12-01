param(
    [Parameter(Mandatory = $true)]
    [string]$ManifestPath,
    [Parameter(Mandatory = $true)]
    [string]$OutputPath
)

$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$winRtExtensionsType = [System.WindowsRuntimeSystemExtensions]

function Wait-WinRTResult {
    param(
        [Parameter(Mandatory = $true)]$Operation,
        [Parameter(Mandatory = $true)][Type]$ResultType
    )

    $asTask = $winRtExtensionsType.GetMethods() |
        Where-Object {
            $_.Name -eq "AsTask" -and
            $_.IsGenericMethod -and
            $_.GetParameters().Count -eq 1
        } |
        Select-Object -First 1
    if ($null -eq $asTask) {
        throw "Could not find the WinRT AsTask bridge."
    }

    $task = $asTask.MakeGenericMethod($ResultType).Invoke(
        $null, @($Operation)
    )
    return $task.GetAwaiter().GetResult()
}

$ocrEngineType = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$engine = $ocrEngineType::TryCreateFromUserProfileLanguages()
if ($null -eq $engine) {
    throw "Windows OCR is unavailable for the installed user-profile languages."
}

$storageFileType = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
$streamType = [Windows.Storage.Streams.IRandomAccessStreamWithContentType, Windows.Storage, ContentType=WindowsRuntime]
$bitmapDecoderType = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$softwareBitmapType = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$ocrResultType = [Windows.Media.Ocr.OcrResult, Windows.Foundation, ContentType=WindowsRuntime]

$manifest = Get-Content -LiteralPath $ManifestPath -Raw -Encoding UTF8 |
    ConvertFrom-Json
$results = @(
    foreach ($entry in $manifest) {
        $file = Wait-WinRTResult `
            ($storageFileType::GetFileFromPathAsync($entry.crop_path)) `
            $storageFileType
        $stream = Wait-WinRTResult ($file.OpenReadAsync()) $streamType
        $decoder = Wait-WinRTResult `
            ($bitmapDecoderType::CreateAsync($stream)) `
            $bitmapDecoderType
        $bitmap = Wait-WinRTResult `
            ($decoder.GetSoftwareBitmapAsync()) `
            $softwareBitmapType
        $recognized = Wait-WinRTResult `
            ($engine.RecognizeAsync($bitmap)) `
            $ocrResultType

        [PSCustomObject]@{
            frame = $entry.frame
            text = $recognized.Text
            language = $engine.RecognizerLanguage.LanguageTag
        }
    }
)

$json = ConvertTo-Json -InputObject $results -Depth 5
[System.IO.File]::WriteAllText(
    $OutputPath,
    $json,
    [System.Text.UTF8Encoding]::new($false)
)
