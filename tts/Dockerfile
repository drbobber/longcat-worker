# Chatterbox TTS worker for RunPod Serverless: standard and Turbo, chatterbox-tts 0.1.7.
# Weights (MIT, Resemble AI) are baked in, so the worker needs no network volume and can run in
# any data center. Voice reference files are NOT in the image: each job sends its own.
# chatterbox-tts pins torch==2.6 and numpy<1.26, which is why this image is Python 3.11.
FROM python:3.11-slim

ENV DEBIAN_FRONTEND=noninteractive \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONUNBUFFERED=1 \
    HF_HOME=/models/hf

RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg libsndfile1 git \
    && rm -rf /var/lib/apt/lists/*

RUN pip install torch==2.6.0 torchaudio==2.6.0 --index-url https://download.pytorch.org/whl/cu124
RUN pip install chatterbox-tts==0.1.7
# Separate step: runpod needs tomlkit>=0.15, gradio (a chatterbox dependency this worker never
# imports) wants <0.14. pip then only warns about gradio.
RUN pip install runpod==2.4.1 && python -c "import runpod, chatterbox, torch; print('imports ok', torch.__version__)"
RUN python -c "import torch; v = torch.__version__; print('torch', v); assert v == '2.6.0+cu124', v"

# Download both models at build time (loaded on CPU only to fetch the files).
RUN python -c "from chatterbox.tts import ChatterboxTTS; ChatterboxTTS.from_pretrained(device='cpu'); print('standard ok')"
RUN python -c "from chatterbox.tts_turbo import ChatterboxTurboTTS; ChatterboxTurboTTS.from_pretrained(device='cpu'); print('turbo ok')" \
    && du -sh /models/hf
ENV HF_HUB_OFFLINE=1

COPY tts/handler.py /handler.py
CMD ["python", "-u", "/handler.py"]
