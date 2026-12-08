# Convert a genuine screen recording into the README demo assets.
#   assets/demo/knowva-ai-demo.mp4  (H.264, 1280 px wide, no audio, web-optimised)
#   assets/demo/knowva-ai-demo.gif  (preview: 960 px wide, 8 fps, palette-optimised)
# Requires FFmpeg on PATH:  winget install --id Gyan.FFmpeg -e
param(
    [Parameter(Mandatory = $true)][string]$Recording,
    [string]$Start = '0',          # trim start (seconds or hh:mm:ss)
    [string]$Duration = '90',      # max length of the MP4 in seconds
    [string]$GifDuration = '20',   # length of the GIF preview in seconds
    [int]$GifWidth = 960
)
$ErrorActionPreference = 'Stop'
if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
    Write-Error 'FFmpeg not found. Install it with: winget install --id Gyan.FFmpeg -e  (then open a new terminal)'
}
if (-not (Test-Path $Recording)) { Write-Error "Recording not found: $Recording" }

$root = Split-Path -Parent $PSScriptRoot
$out = Join-Path $root 'assets\demo'
New-Item -ItemType Directory -Force $out | Out-Null
$mp4 = Join-Path $out 'knowva-ai-demo.mp4'
$gif = Join-Path $out 'knowva-ai-demo.gif'
$palette = Join-Path $env:TEMP 'knowva-palette.png'

ffmpeg -y -ss $Start -t $Duration -i $Recording -an -vf "scale=1280:-2:flags=lanczos,fps=30" `
    -c:v libx264 -preset slow -crf 26 -pix_fmt yuv420p -movflags +faststart $mp4
if ($LASTEXITCODE -ne 0) { Write-Error 'MP4 encoding failed' }

$filters = "fps=8,scale=${GifWidth}:-1:flags=lanczos"
ffmpeg -y -ss $Start -t $GifDuration -i $Recording -vf "$filters,palettegen=max_colors=128:stats_mode=diff" $palette
ffmpeg -y -ss $Start -t $GifDuration -i $Recording -i $palette `
    -lavfi "$filters [x]; [x][1:v] paletteuse=dither=bayer:bayer_scale=5:diff_mode=rectangle" $gif
if ($LASTEXITCODE -ne 0) { Write-Error 'GIF encoding failed' }

Get-Item $mp4, $gif | Select-Object Name, @{n = 'MB'; e = { [math]::Round($_.Length / 1MB, 2) } }
Write-Host 'Keep the MP4 under ~25 MB for the repository; otherwise attach it to a GitHub Release.'
