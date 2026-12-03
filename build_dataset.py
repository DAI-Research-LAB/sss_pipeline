"""Assemble a reproducible training/test manifest from run outputs (reviewer R2.3).

Samples are the products of one variant, taken from the mosaic manifests with their lineage and parameters. The
split is decided per segment, int(SHA-256(segment global id), 16) mod 10 < 8 -> train, so all products of a segment
fall in the same split and the split does not depend on the order or number of runs. Two runs of the same source
file are refused (their segments cover the same pings). Every product file is checked against its recorded SHA-256.
  python build_dataset.py ../../runs/NBP0505 ../../runs/NBP1001 ... [--variant rms_flat] [--out ...] [--selftest]
"""
import argparse
import hashlib
import json
import os
import sys

import sss_pipeline as sp

HERE = os.path.dirname(os.path.abspath(__file__))
RULE = "int(sha256(segment global_id), 16) mod 10 < 8 -> train, else test"


def split_of(segment_gid):
    return "train" if int(hashlib.sha256(segment_gid.encode()).hexdigest(), 16) % 10 < 8 else "test"


def build(runs, variant):
    samples, prep, sources = [], {}, {}
    for run in runs:
        name = os.path.basename(os.path.normpath(run))
        rec = json.load(open(os.path.join(run, "run_record.json"), encoding="utf-8"))
        if rec.get("status") != "complete" or "run_id" not in rec:
            raise SystemExit(f"{name}: not a complete v1.2 run (status {rec.get('status')})")
        src = rec["ingestion"]["source_sha256"]
        if src in sources:
            raise SystemExit(f"{name} and {sources[src]} process the same source file; their segments overlap")
        sources[src] = name
        prep[name] = {"run_id": rec["run_id"], "pipeline_version": rec["pipeline_version"],
                      "config_sha256": rec["config_sha256"], "source_sha256": src}
        for m in json.load(open(os.path.join(run, "segment_mosaic_manifest.json"), encoding="utf-8")):
            if m["product"] != variant:
                continue
            if sp.sha256(os.path.join(run, m["file"])) != m["sha256"]:
                raise SystemExit(f"{name}/{m['file']}: file does not match its recorded SHA-256")
            seg_gid = f"{m['run_id']}/{m['segment_id']}"
            samples.append({"global_id": m["global_id"], "run_id": m["run_id"], "segment_id": m["segment_id"],
                            "product": m["product"], "file": f"{name}/{m['file']}", "sha256": m["sha256"],
                            "params": m["params"], "split": split_of(seg_gid)})
    samples.sort(key=lambda s: s["global_id"])
    n_train = sum(s["split"] == "train" for s in samples)
    return {"selection": {"runs": sorted(prep), "variant": variant, "filter": "all segments of each run"},
            "split": {"rule": RULE, "unit": "segment", "ratio": "8:2"},
            "preprocessing": prep,
            "counts": {"n_samples": len(samples), "n_datasets": len(prep), "n_train": n_train,
                       "n_test": len(samples) - n_train},
            "samples": samples,
            "manifest_sha256": hashlib.sha256(sp.canonical_json(samples)).hexdigest()}


def shared_segments(m):
    seg = lambda s: f"{s['run_id']}/{s['segment_id']}"
    return {seg(s) for s in m["samples"] if s["split"] == "train"} & {seg(s) for s in m["samples"] if s["split"] == "test"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", nargs="+")
    ap.add_argument("--variant", default="rms_flat")
    ap.add_argument("--out", default=os.path.join(HERE, "..", "..", "runs", "bench", "ml_manifest.json"))
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    m = build(a.runs, a.variant)
    m["counts"]["shared_segments"] = len(shared_segments(m))
    if a.selftest:
        again = build(list(reversed(a.runs)), a.variant)                 # run order must not matter
        assert again["manifest_sha256"] == m["manifest_sha256"], "manifest not reproducible"
        assert m["counts"]["shared_segments"] == 0, "a segment is in both splits"
        assert m["counts"]["n_train"] > 0 and m["counts"]["n_test"] > 0
        m["counts"]["rebuild_identical"] = True
        print("selftest ok:", m["counts"], m["manifest_sha256"][:16])
    json.dump(m, open(a.out, "w", encoding="utf-8"), indent=1)
    print(json.dumps(m["counts"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
