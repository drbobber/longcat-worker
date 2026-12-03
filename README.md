# longcat-worker

RunPod Serverless worker for LongCat-Video-Avatar 1.6 (lip-synced talking clips from one start
image, one speech file and a prompt). It packs the stack that the pod runs in
`~/repos/runpod-comfy/tests/run-07`, `run-13` and `run-16` installed by hand on every pod. #ai

| Part | Version |
|---|---|
| ComfyUI | v0.46.0 (git tag), started with `--use-ck-attention` |
| PyTorch | 2.14.1+cu132 (the build fails on any other torch) |
| Node pack | `PedroMarinhoDev/ComfyUI-LongCat-Avatar` at `31fbd22` (GPL-3.0) |
| Handler | `handler.py`, RunPod SDK 2.4.1 |
| Base | `ubuntu:24.04`, Python 3.12 in `/opt/venv` |

## Models are not in the image

They stay on the RunPod network volume `longcat-models` (`jnsl41juo1`, EU-RO-1, 50 GB).
A serverless worker mounts it at `/runpod-volume`; the image links `/comfyui/models` to
`/runpod-volume/ComfyUI/models`, the tree the pod runs filled. The handler checks the six
files at start and fails with a clear message if the volume is not attached.
The endpoint must therefore run in EU-RO-1 with this volume attached. All weights are MIT.

## Build (no Docker on agent-core)

`.github/workflows/build.yml` builds on a GitHub runner and pushes to
`ghcr.io/<owner>/longcat-worker:<tag>`:

```bash
gh workflow run build-image -f tag=v0.1.0
```

## Job input and output

See the docstring of `handler.py`. Smallest job: `image_b64`, `audio_b64`, `prompt`.
The result carries `video_b64` (hevc + aac mp4), `comfy_seconds`, `worker_cold`, the versions the
worker really runs and `log_flags` (counts of `hostbuf_grow`, "Performance will be terrible",
tracebacks and out-of-memory lines in the ComfyUI log during the job).
Videos over 7 MB are written to `<volume>/out/` instead and the path is returned.

## Send one clip

```bash
~/repos/agent-kit/bin/keys run /dev -- python3 client/run_clip.py ENDPOINT_ID b3.3_sami \
  in/sami_I3.png in/b3.3_sami.wav "PROMPT" out/
```

## Endpoint settings

Queue endpoint, GPU pool `ADA_24` (RTX 4090, 1.34 USD/h on 2026-12-03), data center EU-RO-1,
CUDA 13.2, `workersMin` 0, `workersMax` 1, idle timeout 5 s, execution timeout 20 min,
container disk 20 GB. Billing runs per second while a worker is up, including the model load
of a cold start.

## Checked without a GPU

`handler.py` was run against a stub ComfyUI server: success path, failed run, missing input,
missing volume, clean-up of input and output files. The real image is only proven by a job
on the endpoint.
