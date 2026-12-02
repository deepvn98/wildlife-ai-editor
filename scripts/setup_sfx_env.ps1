# Creates the LOCAL analysis environment of the automatic Sound Designer (separate from the backend's own venv):
#   %APPDATA%\WildlifeAIEditor\sfx\env   python with torch (CUDA 12.1), ultralytics, transformers, opencv, numpy
#   %APPDATA%\WildlifeAIEditor\sfx\yolov8s.pt   the YOLOv8s weights
# Needs Python 3.11 on PATH, an NVIDIA GPU with a recent driver (CPU works but is very slow) and about 6 GB of disk. Downloads: torch/torchvision wheels, the packages, yolov8s.pt and, on the first
# analysis, the SigLIP model from Hugging Face (cached afterwards). Nothing from your project is uploaded anywhere.
# Run:  powershell -ExecutionPolicy Bypass -File scripts\setup_sfx_env.ps1
$ErrorActionPreference = "Stop"
$root = Join-Path $env:APPDATA "WildlifeAIEditor\sfx"
$envDir = Join-Path $root "env"
New-Item -ItemType Directory -Force $root | Out-Null
if (-not (Test-Path (Join-Path $envDir "Scripts\python.exe"))) { python -m venv $envDir }
$py = Join-Path $envDir "Scripts\python.exe"
& $py -m pip install --upgrade pip
& $py -m pip install torch==2.5.1 torchvision==0.20.1 --index-url https://download.pytorch.org/whl/cu121
& $py -m pip install ultralytics transformers==4.46.3 opencv-python numpy pillow psutil sentencepiece protobuf    # sentencepiece + protobuf: the SigLIP tokenizer needs them
$w = Join-Path $root "yolov8s.pt"
if (-not (Test-Path $w)) { Invoke-WebRequest -Uri "https://github.com/ultralytics/assets/releases/download/v8.3.0/yolov8s.pt" -OutFile $w }
& $py -c "import torch; print('CUDA available:', torch.cuda.is_available())"
& $py -c "import sentencepiece, google.protobuf; print('SigLIP tokenizer libraries OK')"
Write-Host "Done. The app finds this environment by itself (Settings > SFX can override the paths)."
