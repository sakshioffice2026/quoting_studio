$repo   = "d:\Quoting Studio\quoting_studio"
$python = Join-Path $repo "venv\Scripts\python.exe"
$base   = "d:\Quoting Studio\btl_test"

$photos  = Join-Path $base "photos"
$overlay = Join-Path $base "overlay.png"
$corners = Join-Path $base "corners.json"
$out     = Join-Path $base "out"

if (-not $env:BTL_SAM_CHECKPOINT) {
    $env:BTL_SAM_CHECKPOINT = "d:\Quoting Studio\btl_models\mobile_sam.pt"
}

# Uncomment to test AI enhance:
# $env:BTL_ENHANCE_URL   = "https://YOUR-USER-YOUR-SPACE.hf.space"
# $env:BTL_ENHANCE_TOKEN = "hf_xxx"

& $python "d:\Quoting Studio\btl_batch_test.py" `
    --photos $photos `
    --overlay $overlay `
    --corners $corners `
    --out $out `
    --strengths "0.25,0.35,0.45"

# Add --enhance to the command above to run the cloud enhance sweep.
