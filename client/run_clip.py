#!/usr/bin/env python3
"""Send one clip to the LongCat endpoint and save the result.

  keys run /dev -- python3 client/run_clip.py ENDPOINT_ID NAME IMAGE AUDIO "PROMPT" OUT_DIR [SEED]

Needs RUNPOD_API_KEY in the environment (never printed). Writes OUT_DIR/NAME.mp4 and
OUT_DIR/NAME.json (the job result without the video, plus client wall time and the
delayTime and executionTime RunPod reports). A cold worker can take several minutes.
"""
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.request

endpoint, name, image, audio, prompt, out_dir = sys.argv[1:7]
seed = int(sys.argv[7]) if len(sys.argv) > 7 else 42
KEY = os.environ["RUNPOD_API_KEY"]
BASE = f"https://api.runpod.ai/v2/{endpoint}"


def call(path, body=None):
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer " + KEY})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        return {"http_error": e.code, "body": e.read().decode(errors="replace")[:2000]}


def b64(path):
    with open(path, "rb") as f:
        return base64.b64encode(f.read()).decode()


payload = {"input": {"name": name, "prompt": prompt, "seed": seed, "width": 832, "height": 480,
                     "image_b64": b64(image), "image_ext": os.path.splitext(image)[1].lstrip("."),
                     "audio_b64": b64(audio), "audio_ext": os.path.splitext(audio)[1].lstrip(".")},
           # Hard stop on the RunPod side, so a stuck job cannot bill past 20 minutes.
           "policy": {"executionTimeout": 1200000, "ttl": 1800000}}
t0 = time.time()
res = call("/run", payload)
job_id = res.get("id")
if not job_id:
    print("SUBMIT FAILED", json.dumps(res)[:2000])
    sys.exit(1)
print("job", job_id, flush=True)
last = None
while True:
    time.sleep(5)
    st = call(f"/status/{job_id}")
    if st.get("status") != last:
        last = st.get("status")
        print(round(time.time() - t0), "s", last, flush=True)
    if last in ("COMPLETED", "FAILED", "CANCELLED", "TIMED_OUT"):
        break
    if time.time() - t0 > 1500:
        call(f"/cancel/{job_id}", {})
        print("client gave up after 1500 s and cancelled the job")
        sys.exit(1)

os.makedirs(out_dir, exist_ok=True)
out = st.get("output") or {}
record = {"job_id": job_id, "status": last, "client_seconds": round(time.time() - t0, 1),
          "delayTime_ms": st.get("delayTime"), "executionTime_ms": st.get("executionTime"),
          "workerId": st.get("workerId"), "error": st.get("error")}
if isinstance(out, dict):
    video = out.pop("video_b64", None)
    record["output"] = out
    if video:
        with open(os.path.join(out_dir, name + ".mp4"), "wb") as f:
            f.write(base64.b64decode(video))
        record["saved"] = os.path.join(out_dir, name + ".mp4")
else:
    record["output"] = out
with open(os.path.join(out_dir, name + ".json"), "w") as f:
    json.dump(record, f, indent=1)
print(json.dumps(record, indent=1)[:3000])
sys.exit(0 if last == "COMPLETED" and record.get("saved") else 1)
