"""Per-stage time, peak memory and I/O against ping count (reviewer R1.1, R2.1).

Runs the pipeline in a fresh process for each ping count and collects run_record.json "resources";
fits time, output bytes and peak memory per ping by least squares for extrapolation.
  python profile_stages.py --xtf <f> --dataset NBP0505 [--pings 2000 4000 8000 all]
Writes runs/bench/profile.json. Bulky outputs of each profiling run are deleted after measuring
(only run_record.json is kept) to save disk space.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
BENCH = os.path.join(HERE, "..", "..", "runs", "bench")


def dir_bytes(p):
    return sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(p) for f in fs)


def fit(x, y):
    """Least-squares y = a + b x; returns intercept, slope and R^2."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    b, a = np.polyfit(x, y, 1)
    r2 = 1 - ((y - (a + b * x)) ** 2).sum() / max(((y - y.mean()) ** 2).sum(), 1e-12)
    return {"intercept": float(a), "slope": float(b), "r2": round(float(r2), 4)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--xtf", required=True)
    ap.add_argument("--dataset", required=True)
    ap.add_argument("--pings", nargs="+", default=["2000", "4000", "8000", "all"])
    ap.add_argument("--work", default=os.path.join(BENCH, "profile"), help="scratch folder for the profiling runs (e.g. on the disk to be measured)")
    ap.add_argument("--refit", action="store_true", help="recompute the summary from runs/bench/profile.json only")
    a = ap.parse_args()
    if a.refit:
        return write(summarize(a.dataset, json.load(open(os.path.join(BENCH, "profile.json"), encoding="utf-8"))["sizes"]))
    sizes = []
    for n in a.pings:
        out = os.path.join(a.work, n)
        shutil.rmtree(out, ignore_errors=True)
        cmd = [sys.executable, os.path.join(HERE, "sss_pipeline.py"), "--xtf", a.xtf, "--dataset", a.dataset, "--out", out]
        if n != "all":
            cmd += ["--max-pings", n]
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL)
        rec = json.load(open(os.path.join(out, "run_record.json"), encoding="utf-8"))
        idx = json.load(open(os.path.join(out, "sss_index.geojson"), encoding="utf-8"))
        n_seg = sum(f["properties"]["kind"] == "segment" for f in idx["features"])
        res = rec["resources"]
        sizes.append({"setting": n, "n_pings": len(open(os.path.join(out, "pings.csv"), encoding="utf-8").readlines()) - 1,
                      "n_segments": n_seg, "output_mb": round(dir_bytes(out) / 1e6, 1),
                      "total_s": round(sum(r["time_s"] for r in res.values()), 1),
                      "peak_working_set_mb": max(r["peak_working_set_mb"] for r in res.values()),
                      "stages": res})
        print(json.dumps({k: v for k, v in sizes[-1].items() if k != "stages"}))
        for f in os.listdir(out):                       # keep only the run record
            p = os.path.join(out, f)
            shutil.rmtree(p) if os.path.isdir(p) else (None if f == "run_record.json" else os.remove(p))
    return write(summarize(a.dataset, sizes))


def summarize(dataset, sizes):
    """Linear fits over ping count and extrapolations at this file's ping density (pings per source byte)."""
    for s in sizes:
        s["read_mb"] = round(sum(r["read_mb"] for r in s["stages"].values()), 1)
        s["written_mb"] = round(sum(r["written_mb"] for r in s["stages"].values()), 1)
    x = [s["n_pings"] for s in sizes]
    prod = "5-7_products_metrics"
    t, o, m = (fit(x, [s[k] for s in sizes]) for k in ("total_s", "output_mb", "peak_working_set_mb"))
    full = sizes[-1]
    src = json.load(open(os.path.join(BENCH, "profile", full["setting"], "run_record.json"), encoding="utf-8"))
    density = full["n_pings"] / src["ingestion"]["source_bytes"]

    def at(nbytes):
        n = density * nbytes
        return {"pings": round(n), "hours_single_process": round((t["intercept"] + t["slope"] * n) / 3600, 1),
                "output_gb": round((o["intercept"] + o["slope"] * n) / 1e3, 1),
                "peak_mb_if_one_file": round(m["intercept"] + m["slope"] * n)}
    return {"dataset": dataset, "sizes": sizes, "fit_time_s": t, "fit_output_mb": o, "fit_peak_mb": m,
            "ms_per_ping": round(t["slope"] * 1e3, 2), "kb_out_per_ping": round(o["slope"] * 1e3, 1),
            "kb_mem_per_ping": round(m["slope"] * 1e3, 1),
            "s_per_segment": round(full["stages"][prod]["time_s"] / full["n_segments"], 2),
            "products_share": round(full["stages"][prod]["time_s"] / full["total_s"], 3),
            "extrapolate_1gb": at(1e9), "extrapolate_100gb": at(100e9)}


def write(res):
    json.dump(res, open(os.path.join(BENCH, "profile.json"), "w", encoding="utf-8"), indent=1)
    print(json.dumps({k: v for k, v in res.items() if k != "sizes"}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
