#!/usr/bin/env python3
"""RunPod Serverless handler: one LongCat-Video-Avatar 1.6 clip per job.

The worker starts ComfyUI once (cold start), then each job writes the start image and the
speech file to ComfyUI/input, queues the same API workflow the pod runs used
(runpod-comfy tests/run-16-pillar-avatars/pod/run.py) and returns the video.

Job input:
  image_b64 | image_url   start frame (png or jpg)                      required
  audio_b64 | audio_url   clean speech, any ffmpeg-readable format      required
  prompt                  scene, subject, camera, in one paragraph      required
  width, height           default 832 x 480
  seed                    default 42
  name                    file name stem, default "clip"
  save_to_volume          also copy the video to <volume>/out/<name>_<job id>.mp4
  max_segments, mix_steps, mix_alpha, ref_img_index, sampler_name   node defaults of run 16

Job output: video_b64 (left out above INLINE_LIMIT, then read volume_path), filename, bytes,
comfy_seconds, job_seconds, worker_cold (first job of this worker), versions, log_flags.
"""
import base64
import collections
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

COMFY = os.environ.get("COMFY_DIR", "/comfyui")
PORT = int(os.environ.get("COMFY_PORT", "8188"))
API = f"http://127.0.0.1:{PORT}"
MODELS = os.environ.get("MODELS_ON_VOLUME", "/runpod-volume/ComfyUI/models")
VOLUME_OUT = os.environ.get("VOLUME_OUT", "/runpod-volume/out")
START_TIMEOUT = int(os.environ.get("COMFY_START_TIMEOUT", "600"))
JOB_TIMEOUT = int(os.environ.get("COMFY_JOB_TIMEOUT", "3000"))
# A /run result may be 10 MB. Base64 adds a third, so 7 MB of video is the safe ceiling.
INLINE_LIMIT = int(os.environ.get("INLINE_LIMIT_BYTES", str(7 * 1024 * 1024)))
D = "longcat-video-avatar/"

REQUIRED_MODELS = [
    "diffusion_models/" + D + "longcat_video_avatar_1.6_int8_convrot.safetensors",
    "loras/" + D + "longcat_video_avatar_1.6_dmd_lora_bf16.safetensors",
    "loras/" + D + "longcat_video_avatar_1.6_opsd_lora_bf16.safetensors",
    "text_encoders/umt5_xxl_fp16.safetensors",
    "vae/wan_2.1_vae.safetensors",
    "audio_encoders/whisper_large_v3_encoder_fp16.safetensors",
]

log_tail = collections.deque(maxlen=400)
log_flags = collections.Counter()
FLAG_PATTERNS = {
    "hostbuf_grow": re.compile(r"hostbuf_grow"),
    "performance_terrible": re.compile(r"Performance will be terrible", re.I),
    "traceback": re.compile(r"Traceback \(most recent call last\)"),
    "out_of_memory": re.compile(r"out of memory|OutOfMemoryError", re.I),
}
state = {"proc": None, "jobs_done": 0, "start_seconds": None, "start_error": None}


def pump(stream):
    """Copy ComfyUI output to the worker log, keep a tail and count the lines we care about."""
    for raw in iter(stream.readline, b""):
        line = raw.decode(errors="replace").rstrip()
        print("[comfy] " + line, flush=True)
        log_tail.append(line)
        for flag, pattern in FLAG_PATTERNS.items():
            if pattern.search(line):
                log_flags[flag] += 1


def call(path, body=None, timeout=60):
    req = urllib.request.Request(API + path, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        return {"http_error": e.code, "body": e.read().decode(errors="replace")[:4000]}


def missing_models():
    return [m for m in REQUIRED_MODELS if not os.path.isfile(os.path.join(MODELS, m))]


def start_comfy():
    """Start ComfyUI and wait for its API. Called once per worker, before the first job."""
    t0 = time.time()
    missing = missing_models()
    if missing:
        state["start_error"] = (f"model files missing under {MODELS}: {missing}. "
                                "Is the network volume attached to the endpoint?")
        print(state["start_error"], flush=True)
        return
    cmd = [sys.executable, "-u", "main.py", "--listen", "127.0.0.1", "--port", str(PORT),
           "--use-ck-attention", "--disable-auto-launch"] + os.environ.get("COMFY_EXTRA_ARGS", "").split()
    proc = subprocess.Popen(cmd, cwd=COMFY, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    state["proc"] = proc
    threading.Thread(target=pump, args=(proc.stdout,), daemon=True).start()
    while time.time() - t0 < START_TIMEOUT:
        if proc.poll() is not None:
            state["start_error"] = f"ComfyUI exited with code {proc.returncode} during start"
            return
        try:
            with urllib.request.urlopen(API + "/system_stats", timeout=5) as r:
                stats = json.loads(r.read())
            state["system"] = stats.get("system", {})
            state["devices"] = stats.get("devices", [])
            state["start_seconds"] = round(time.time() - t0, 1)
            print(f"comfy-up in {state['start_seconds']} s", flush=True)
            return
        except Exception:
            time.sleep(2)
    state["start_error"] = f"ComfyUI did not answer within {START_TIMEOUT} s"


def fetch(job_input, key, dest):
    """Write input `<key>_b64` or `<key>_url` to dest."""
    b64, url = job_input.get(key + "_b64"), job_input.get(key + "_url")
    if b64:
        if "," in b64[:80]:  # data: URI prefix
            b64 = b64.split(",", 1)[1]
        with open(dest, "wb") as f:
            f.write(base64.b64decode(b64))
    elif url:
        if not url.startswith(("https://", "http://")):
            raise ValueError(f"{key}_url must be http(s)")
        req = urllib.request.Request(url, headers={"User-Agent": "longcat-worker"})
        with urllib.request.urlopen(req, timeout=120) as r, open(dest, "wb") as f:
            shutil.copyfileobj(r, f)
    else:
        raise ValueError(f"input needs {key}_b64 or {key}_url")
    if os.path.getsize(dest) == 0:
        raise ValueError(f"{key} is empty")


def ext_of(job_input, key, default):
    ext = job_input.get(key + "_ext")
    if not ext and job_input.get(key + "_url"):
        ext = os.path.splitext(job_input[key + "_url"].split("?")[0])[1].lstrip(".")
    ext = (ext or default).lower()
    return ext if re.fullmatch(r"[a-z0-9]{2,5}", ext) else default


def build_workflow(image, audio, prompt, width, height, seed, prefix, opt):
    return {
        "2": {"class_type": "LongCatAvatarModelLoader",
              "inputs": {"unet_name": D + "longcat_video_avatar_1.6_int8_convrot.safetensors"}},
        "3": {"class_type": "CLIPLoader",
              "inputs": {"clip_name": "umt5_xxl_fp16.safetensors", "type": "wan", "device": "default"}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["3", 0]}},
        "5": {"class_type": "VAELoader", "inputs": {"vae_name": "wan_2.1_vae.safetensors"}},
        "6": {"class_type": "LoadImage", "inputs": {"image": image}},
        "7": {"class_type": "LoadAudio", "inputs": {"audio": audio}},
        "8": {"class_type": "AudioEncoderLoader",
              "inputs": {"audio_encoder_name": "whisper_large_v3_encoder_fp16.safetensors"}},
        "9": {"class_type": "LongCatAvatarAudioEncode", "inputs": {"audio_encoder": ["8", 0], "audio": ["7", 0]}},
        "10": {"class_type": "LongCatAvatarVideo",
               "inputs": {"model": ["2", 0], "positive": ["4", 0], "vae": ["5", 0], "audio_features": ["9", 0],
                          "audio": ["7", 0],
                          "dmd_lora": D + "longcat_video_avatar_1.6_dmd_lora_bf16.safetensors",
                          "opsd_lora": D + "longcat_video_avatar_1.6_opsd_lora_bf16.safetensors",
                          "seed": seed, "width": width, "height": height, "start_image": ["6", 0],
                          "max_segments": int(opt.get("max_segments", 0)),
                          "sampler_name": opt.get("sampler_name", "euler"),
                          "mix_steps": int(opt.get("mix_steps", 4)),
                          "mix_alpha": float(opt.get("mix_alpha", 1.0)),
                          "ref_img_index": int(opt.get("ref_img_index", 10)),
                          "encoder": opt.get("encoder", "auto")}},
        "11": {"class_type": "SaveVideo",
               "inputs": {"video": ["10", 0], "filename_prefix": prefix, "format": "auto", "codec": "auto"}},
    }


def versions():
    out = {"comfyui": state.get("system", {}).get("comfyui_version"),
           "torch": state.get("system", {}).get("pytorch_version"),
           "python": state.get("system", {}).get("python_version", "").split(" ")[0],
           "comfy_start_seconds": state["start_seconds"]}
    devices = state.get("devices") or []
    if devices:
        out["gpu"] = devices[0].get("name")
        out["vram_total_gb"] = round(devices[0].get("vram_total", 0) / 2**30, 1)
    return out


def handler(job):
    t0 = time.time()
    if state["start_error"]:
        return {"error": state["start_error"], "log_tail": list(log_tail)[-40:]}
    if state["proc"] is None or state["proc"].poll() is not None:
        return {"error": "ComfyUI is not running", "log_tail": list(log_tail)[-40:]}

    inp = job.get("input") or {}
    job_id = re.sub(r"[^A-Za-z0-9_-]", "", str(job.get("id", "local")))[:60] or "local"
    name = re.sub(r"[^A-Za-z0-9._-]", "_", str(inp.get("name", "clip")))[:80] or "clip"
    prompt = inp.get("prompt")
    if not prompt or not isinstance(prompt, str):
        return {"error": "input.prompt is required"}
    try:
        width, height, seed = int(inp.get("width", 832)), int(inp.get("height", 480)), int(inp.get("seed", 42))
    except (TypeError, ValueError):
        return {"error": "width, height and seed must be integers"}

    image = f"{job_id}.{ext_of(inp, 'image', 'png')}"
    audio = f"{job_id}.{ext_of(inp, 'audio', 'wav')}"
    in_dir, out_sub = os.path.join(COMFY, "input"), f"serverless/{job_id}"
    out_dir = os.path.join(COMFY, "output", out_sub)
    os.makedirs(in_dir, exist_ok=True)
    cold = state["jobs_done"] == 0
    flags_before = dict(log_flags)
    try:
        fetch(inp, "image", os.path.join(in_dir, image))
        fetch(inp, "audio", os.path.join(in_dir, audio))
        wf = build_workflow(image, audio, prompt, width, height, seed, f"{out_sub}/{name}", inp)

        t1 = time.time()
        res = call("/prompt", {"prompt": wf})
        pid = res.get("prompt_id")
        if not pid:
            return {"error": "ComfyUI rejected the workflow", "detail": res}
        while True:
            time.sleep(2)
            if state["proc"].poll() is not None:
                return {"error": f"ComfyUI exited with code {state['proc'].returncode} during the job",
                        "log_tail": list(log_tail)[-60:]}
            if time.time() - t1 > JOB_TIMEOUT:
                call("/interrupt", {})
                return {"error": f"no result after {JOB_TIMEOUT} s", "log_tail": list(log_tail)[-60:]}
            hist = call(f"/history/{pid}")
            if pid in hist:
                break
        comfy_seconds = round(time.time() - t1, 1)
        status = hist[pid].get("status", {})
        if status.get("status_str") != "success":
            return {"error": "ComfyUI run failed", "status": status.get("status_str"),
                    "messages": status.get("messages"), "log_tail": list(log_tail)[-60:]}

        files = sorted(f for f in glob.glob(os.path.join(out_dir, "*")) if os.path.isfile(f))
        if not files:
            return {"error": "run succeeded but wrote no file", "outputs": hist[pid].get("outputs")}
        path = files[-1]
        size = os.path.getsize(path)
        out = {"name": name, "filename": os.path.basename(path), "bytes": size, "comfy_seconds": comfy_seconds,
               "worker_cold": cold, "width": width, "height": height, "seed": seed,
               "versions": versions(),
               "log_flags": {k: log_flags[k] - flags_before.get(k, 0) for k in FLAG_PATTERNS}}
        if inp.get("save_to_volume") or size > INLINE_LIMIT:
            os.makedirs(VOLUME_OUT, exist_ok=True)
            dest = os.path.join(VOLUME_OUT, f"{name}_{job_id}{os.path.splitext(path)[1]}")
            shutil.copyfile(path, dest)
            out["volume_path"] = dest
        if size <= INLINE_LIMIT:
            with open(path, "rb") as f:
                out["video_b64"] = base64.b64encode(f.read()).decode()
            out["video_ext"] = os.path.splitext(path)[1].lstrip(".") or "mp4"
        out["job_seconds"] = round(time.time() - t0, 1)
        return out
    except Exception as e:  # the job fails with a readable reason instead of a worker crash
        return {"error": f"{type(e).__name__}: {e}", "log_tail": list(log_tail)[-40:]}
    finally:
        state["jobs_done"] += 1
        for f in (os.path.join(in_dir, image), os.path.join(in_dir, audio)):
            if os.path.exists(f):
                os.remove(f)
        shutil.rmtree(out_dir, ignore_errors=True)


if __name__ == "__main__":
    import runpod

    start_comfy()
    runpod.serverless.start({"handler": handler})
