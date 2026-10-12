$repo   = "d:\Quoting Studio\quoting_studio"
$python = Join-Path $repo "venv\Scripts\python.exe"

& $python -m pip uninstall -y opencv-python opencv-python-headless simple-lama-inpainting

& $python -m pip install "numpy>=2,<2.8" "pillow>=11.0.0"
& $python -m pip install --force-reinstall --no-deps opencv-python-headless
& $python -m pip install --no-deps simple-lama-inpainting
& $python -m pip install pydantic

& $python -c "import numpy, PIL, cv2; print('numpy', numpy.__version__, '| pillow', PIL.__version__, '| cv2', cv2.__version__)"
& $python -c "from simple_lama_inpainting import SimpleLama; print('lama import ok')"
& $python -c "from mobile_sam import sam_model_registry, SamPredictor; print('mobile_sam import ok')"
& $python -m pip check
