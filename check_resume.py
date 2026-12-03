"""Interruption and resume check (paper Section IV, operational reliability; reviewer R2.5).

1. Reference run of the first N pings into <out>/ref.
2. Same run into <out>/int, killed (hard, like a crash) after K segments were reported done.
3. Count final-named files that differ from the reference (partial files) and leftover temporary files.
4. Rerun into <out>/int: it must resume, reuse the completed segments, and reproduce the reference outputs.
5. Rerun again: it must report "already complete". 6. A different configuration into <out>/int must be refused.
  python check_resume.py --xtf <file> --dataset NBP0505 [--max-pings 4000] [--kill-after-segments 10]
Writes runs/bench/resume.json; exit 1 on failure.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys

import sss_pipeline as sp

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = ("raw_arrays", "previews", "mosaics", "metadata")


def cmd(a, out, max_pings):
    return [sys.executable, "-u", os.path.join(HERE, "sss_pipeline.py"), "--xtf", a.xtf, "--dataset", a.dataset,
            "--out", out, "--max-pings", str(max_pings)]


def data_files(out):
    for d in DATA:
        for root, _, files in os.walk(os.path.join(out, d)):
            for f in files:
                yield os.path.relpath(os.path.join(root, f), out)
    if os.path.exists(os.path.join(out, "pings.csv")):
        yield "pings.csv"


def record(out):
    return json.load(open(os.path.join(out, "run_record.json"), encoding="utf-8"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--xtf", required=True)
    ap.add_argument("--dataset", required=True)
    ap.add_argument("--out", default=os.path.join(HERE, "..", "..", "runs", "bench", "resume"))
    ap.add_argument("--max-pings", type=int, default=4000)
    ap.add_argument("--kill-after-segments", type=int, default=10)
    a = ap.parse_args()
    os.environ.setdefault("SOURCE_DATE_EPOCH", "0")          # identical metadata dates in every run
    ref, intr = os.path.join(a.out, "ref"), os.path.join(a.out, "int")
    shutil.rmtree(a.out, ignore_errors=True)

    subprocess.run(cmd(a, ref, a.max_pings), check=True, stdout=subprocess.DEVNULL)
    R = record(ref)

    p = subprocess.Popen(cmd(a, intr, a.max_pings), stdout=subprocess.PIPE, text=True)
    done = 0
    for line in p.stdout:
        if "seg_" in line:
            done += 1
            if done >= a.kill_after_segments:
                p.kill()
                break
    p.wait()
    status_after_kill = record(intr).get("status")
    markers = len(os.listdir(os.path.join(intr, "_progress")))
    tmp_left = sum(".tmp-" in f for _, _, fs in os.walk(intr) for f in fs)
    partial = [f for f in data_files(intr) if not os.path.exists(os.path.join(ref, f))
               or sp.sha256(os.path.join(intr, f)) != sp.sha256(os.path.join(ref, f))]

    r2 = subprocess.run(cmd(a, intr, a.max_pings), check=True, capture_output=True, text=True)
    I = record(intr)
    reused = sum("reused" in line for line in r2.stdout.splitlines())
    r3 = subprocess.run(cmd(a, intr, a.max_pings), check=True, capture_output=True, text=True)
    r4 = subprocess.run(cmd(a, intr, a.max_pings - 1000), capture_output=True, text=True)

    res = {"max_pings": a.max_pings, "interrupted_after_segments": done, "status_after_kill": status_after_kill,
           "markers_after_kill": markers, "tmp_files_left": tmp_left, "partial_files_found": len(partial),
           "segments_reused": reused, "resumed_status": I.get("status"),
           "resumed_equal": I["outputs_sha256"] == R["outputs_sha256"]
           and I["products_tree_sha256"] == R["products_tree_sha256"],
           "progress_removed": not os.path.exists(os.path.join(intr, "_progress")),
           "rerun_already_complete": "already complete" in r3.stdout,
           "other_run_refused": r4.returncode == 2,
           "quality_checks": [{k: c[k] for k in ("check", "result")} for c in I.get("quality_checks", [])]}
    res["segments"] = len(json.load(open(os.path.join(intr, "segment_preview_manifest.json"), encoding="utf-8")))
    res["pass"] = (status_after_kill == "running" and res["partial_files_found"] == 0 and reused == markers > 0
                   and res["resumed_equal"] and res["resumed_status"] == "complete" and res["progress_removed"]
                   and res["rerun_already_complete"] and res["other_run_refused"]
                   and all(c["result"] == "pass" for c in res["quality_checks"]))
    if partial:
        res["partial_examples"] = partial[:5]
    json.dump(res, open(os.path.join(os.path.dirname(os.path.normpath(a.out)), "resume.json"), "w"), indent=2)
    print(json.dumps(res))
    shutil.rmtree(a.out, ignore_errors=True)                  # 2 x run outputs; the result is in resume.json
    return 0 if res["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
