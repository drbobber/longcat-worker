# LongCat-Video-Avatar 1.6 worker for RunPod Serverless.
# Same stack as the pod runs 07, 13 and 16: ComfyUI 0.46.0, torch 2.14.1+cu132,
# PedroMarinhoDev/ComfyUI-LongCat-Avatar, ComfyUI started with --use-ck-attention.
# No model weights in the image: they stay on the network volume (see README).
FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONUNBUFFERED=1

RUN apt-get update && apt-get install -y --no-install-recommends \
        python3 python3-venv python3-pip git ffmpeg ca-certificates libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

RUN python3 -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH

# torch first, from the CUDA 13.2 wheel index. A cu129 build makes ComfyUI 0.46 print
# "Performance will be terrible" and turns the Comfy Kitchen CUDA backend off (run 07).
ARG TORCH_VERSION=2.14.1
ARG TORCH_INDEX=https://download.pytorch.org/whl/cu132
RUN pip install torch==${TORCH_VERSION} torchvision torchaudio --index-url ${TORCH_INDEX}

ARG COMFYUI_VERSION=v0.46.0
RUN git clone --depth 1 --branch ${COMFYUI_VERSION} https://github.com/Comfy-Org/ComfyUI.git /comfyui \
    && pip install -r /comfyui/requirements.txt

# Node pack (GPL-3.0), pinned. main has not moved since 2026-11-19, so this is the
# commit the pod runs used. The pack has no pip dependencies.
ARG LONGCAT_NODES_SHA=31fbd2209aeaa4c81534a23266f635832336d211
RUN git clone https://github.com/PedroMarinhoDev/ComfyUI-LongCat-Avatar.git \
        /comfyui/custom_nodes/ComfyUI-LongCat-Avatar \
    && git -C /comfyui/custom_nodes/ComfyUI-LongCat-Avatar checkout -q ${LONGCAT_NODES_SHA} \
    && rm -rf /comfyui/custom_nodes/ComfyUI-LongCat-Avatar/.git

RUN pip install runpod==2.4.1

# Fail the build if a later install replaced torch with another build.
RUN python -c "import torch, torchvision, torchaudio; v = torch.__version__; print('torch', v); assert v == '${TORCH_VERSION}+cu132', v"

# Models come from the network volume. RunPod mounts it at /runpod-volume on serverless
# workers; the pod runs wrote the tree to <volume>/ComfyUI/models. The link is dangling
# at build time and resolves when the volume is mounted.
ENV MODELS_ON_VOLUME=/runpod-volume/ComfyUI/models
RUN rm -rf /comfyui/models && ln -s ${MODELS_ON_VOLUME} /comfyui/models

COPY handler.py /handler.py
CMD ["python", "-u", "/handler.py"]
