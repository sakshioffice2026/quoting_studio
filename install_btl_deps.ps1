$repo   = "d:\Quoting Studio\quoting_studio"
$python = Join-Path $repo "venv\Scripts\python.exe"
$models = "d:\Quoting Studio\btl_models"

New-Item -ItemType Directory -Force -Path $models | Out-Null

& $python -m pip install --upgrade pip
& $python -m pip install numpy opencv-python-headless pillow gradio_client
& $python -m pip install torch torchvision timm
& $python -m pip install simple-lama-inpainting
& $python -m pip install "git+https://github.com/ChaoningZhang/MobileSAM.git"

$checkpoint = Join-Path $models "mobile_sam.pt"
if (-not (Test-Path $checkpoint)) {
    Invoke-WebRequest -Uri "https://github.com/ChaoningZhang/MobileSAM/raw/master/weights/mobile_sam.pt" -OutFile $checkpoint
}

[Environment]::SetEnvironmentVariable("BTL_SAM_CHECKPOINT", $checkpoint, "User")
$env:BTL_SAM_CHECKPOINT = $checkpoint

Write-Host "BTL_SAM_CHECKPOINT = $checkpoint"
Write-Host "Set BTL_ENHANCE_URL (and BTL_ENHANCE_TOKEN if the Space is private) to enable AI enhance."
