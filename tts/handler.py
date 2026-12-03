#!/usr/bin/env python3
"""RunPod Serverless handler: one Chatterbox line per job.

Job input:
  text                  the line to speak (keep it under about 40 s of speech; split longer text)   required
  engine                "standard" (default) or "turbo". Turbo reads tags such as [chuckle], [sigh].
  ref_b64 (+ ref_ext)   reference voice, 10 to 20 s of clean speech. Without it: the built-in voice.
  exaggeration          default 0.5
  cfg_weight            default 0.5 (standard only; low values such as 0.05 follow the reference pace)
  temperature           default 0.8
  seed                  default 1
  name                  file name stem, default "line"

Job output: audio_b64 (24 kHz mono WAV), audio_ext, filename, name, audio_seconds, gen_seconds,
engine, worker_cold, versions.
"""
import base64
import os
import re
import tempfile
import time

import torch
import torchaudio as ta

DEVICE = "cuda" if torch.cuda.is_available() else "cpu"
models = {}
state = {"jobs_done": 0}


def get_model(engine):
    if engine not in models:
        t0 = time.time()
        if engine == "turbo":
            from chatterbox.tts_turbo import ChatterboxTurboTTS
            models[engine] = ChatterboxTurboTTS.from_pretrained(device=DEVICE)
        else:
            from chatterbox.tts import ChatterboxTTS
            models[engine] = ChatterboxTTS.from_pretrained(device=DEVICE)
        print(f"loaded {engine} on {DEVICE} in {time.time() - t0:.1f} s", flush=True)
    return models[engine]


def versions():
    import importlib.metadata as md
    out = {"chatterbox_tts": md.version("chatterbox-tts"), "torch": torch.__version__, "device": DEVICE}
    if DEVICE == "cuda":
        out["gpu"] = torch.cuda.get_device_name(0)
    return out


def handler(job):
    t0 = time.time()
    inp = job.get("input") or {}
    text = inp.get("text")
    if not text or not isinstance(text, str) or not text.strip():
        return {"error": "input.text is required"}
    engine = str(inp.get("engine", "standard")).lower()
    if engine not in ("standard", "turbo"):
        return {"error": "engine must be 'standard' or 'turbo'"}
    name = re.sub(r"[^A-Za-z0-9._-]", "_", str(inp.get("name", "line")))[:80] or "line"
    cold = state["jobs_done"] == 0
    tmp = tempfile.mkdtemp(prefix="tts_")
    try:
        try:
            exaggeration = float(inp.get("exaggeration", 0.5))
            cfg_weight = float(inp.get("cfg_weight", 0.5))
            temperature = float(inp.get("temperature", 0.8))
            seed = int(inp.get("seed", 1))
        except (TypeError, ValueError):
            return {"error": "exaggeration, cfg_weight, temperature must be numbers and seed an integer"}
        ref = None
        if inp.get("ref_b64"):
            ext = str(inp.get("ref_ext") or "wav").lower()
            ext = ext if re.fullmatch(r"[a-z0-9]{2,5}", ext) else "wav"
            ref = os.path.join(tmp, "ref." + ext)
            b64 = inp["ref_b64"]
            with open(ref, "wb") as f:
                f.write(base64.b64decode(b64.split(",", 1)[1] if "," in b64[:80] else b64))
            if os.path.getsize(ref) < 1000:
                return {"error": "reference audio is empty or too small"}
        model = get_model(engine)
        torch.manual_seed(seed)
        if DEVICE == "cuda":
            torch.cuda.manual_seed_all(seed)
        kw = {"exaggeration": exaggeration, "temperature": temperature}
        if ref:
            kw["audio_prompt_path"] = ref
        if engine == "turbo":
            kw["norm_loudness"] = False
        else:
            kw["cfg_weight"] = cfg_weight
        t1 = time.time()
        wav = model.generate(text, **kw)
        gen_seconds = round(time.time() - t1, 2)
        path = os.path.join(tmp, name + ".wav")
        ta.save(path, wav.detach().cpu(), model.sr)
        with open(path, "rb") as f:
            audio = f.read()
        return {"name": name, "filename": name + ".wav", "audio_b64": base64.b64encode(audio).decode(),
                "audio_ext": "wav", "sample_rate": model.sr,
                "audio_seconds": round(wav.shape[-1] / model.sr, 2), "gen_seconds": gen_seconds,
                "job_seconds": round(time.time() - t0, 2), "engine": engine, "seed": seed,
                "has_ref": bool(ref), "worker_cold": cold, "versions": versions()}
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"}
    finally:
        state["jobs_done"] += 1
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    import runpod

    runpod.serverless.start({"handler": handler})
