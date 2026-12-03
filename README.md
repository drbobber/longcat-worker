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
CUDA 13.2, `workersMin` 0, `workersMax` 1, idle timeout 5 s, execution timeout 20 min (endpoint `longcat-avatar`, `o21d6u8arctfm5`, image `v0.1.1`),
container disk 20 GB. Billing runs per second while a worker is up, including the model load
of a cold start.

## Second worker: Chatterbox TTS (`tts/`)

`tts/Dockerfile` and `tts/handler.py`: chatterbox-tts 0.1.7 (standard and Turbo) on torch 2.6.0+cu124,
Python 3.11, weights baked in (MIT, Resemble AI), no volume needed. One line of text per job, the
reference voice travels in the job (`ref_b64`), the result is a 24 kHz WAV. Build:
`gh workflow run build-image -f worker=tts -f tag=v0.1.0` gives `ghcr.io/drbobber/longcat-worker:tts-v0.1.0`.
Endpoint `chatterbox-tts` (`an5uodnpz3zzyu`): pool `AMPERE_16` (0.58 USD/h), min CUDA 12.4, any data
center, workers min 0 / max 1, idle 5 s. `runpod` is installed after `chatterbox-tts` on purpose (tomlkit
conflict with gradio, which the worker never imports).

## How agents use both workers

Through `~/repos/agent-kit/bin/rp-jobs` (aliases `longcat` and `tts`), a whole list of jobs in one RunPod
batch. Rules and manifest format: `~/repos/agent-kit/skills/serverless-media/SKILL.md`. Voice reference
files: `~/repos/agent-kit/voices/`. `client/run_clip.py` is the single-job test client from run 19.

Measured: `~/repos/runpod-comfy/tests/run-19-longcat-serverless/RESULTS.md` (one clip),
`run-20-longcat-bulk/RESULTS.md` (batch of three), `~/repos/workbench/2026-12-03-tts-serverless/README.md`
(five lines).

## Checked without a GPU

`handler.py` was run against a stub ComfyUI server: success path, failed run, missing input,
missing volume, clean-up of input and output files. The real image is only proven by a job
on the endpoint.
