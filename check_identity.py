"""Run identity check (paper Section III, run and segment identity; reviewer concern R2.2).

Runs the pipeline three times on the first N pings of one file: A, A again into a fresh folder, and B with a
different target segment length. Same inputs must give the same run_id (and identical outputs); a changed
configuration must give a different run_id and different segment global ids.
  python check_identity.py --xtf <file> --dataset NBP0505 [--out ../runs/bench/identity] [--max-pings 2000]
Writes <out>/../identity.json; exit 1 on failure.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def run(xtf, ds, out, max_pings, config=None):
    shutil.rmtree(out, ignore_errors=True)
    cmd = [sys.executable, os.path.join(HERE, "sss_pipeline.py"), "--xtf", xtf, "--dataset", ds, "--out", out,
           "--max-pings", str(max_pings)] + (["--config", config] if config else [])
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL)
    rec = json.load(open(os.path.join(out, "run_record.json"), encoding="utf-8"))
    idx = json.load(open(os.path.join(out, "sss_index.geojson"), encoding="utf-8"))
    gids = {f["properties"]["global_id"] for f in idx["features"] if f["properties"]["kind"] == "segment"}
    return rec, gids


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--xtf", required=True)
    ap.add_argument("--dataset", required=True)
    ap.add_argument("--out", default=os.path.join(HERE, "..", "..", "runs", "bench", "identity"))
    ap.add_argument("--max-pings", type=int, default=2000)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    cfg_b = os.path.join(a.out, "config_b.json")
    import sss_pipeline as sp
    seg = dict(sp.CONFIG["segment"], target_length_m=50.0)
    json.dump({"segment": seg}, open(cfg_b, "w"))
    a1, g1 = run(a.xtf, a.dataset, os.path.join(a.out, "A1"), a.max_pings)
    a2, g2 = run(a.xtf, a.dataset, os.path.join(a.out, "A2"), a.max_pings)
    b, gb = run(a.xtf, a.dataset, os.path.join(a.out, "B"), a.max_pings, cfg_b)
    res = {"same_inputs_same_id": a1["run_id"] == a2["run_id"],
           "same_inputs_same_outputs": a1["outputs_sha256"] == a2["outputs_sha256"]
           and a1["products_tree_sha256"] == a2["products_tree_sha256"],
           "changed_config_new_id": b["run_id"] != a1["run_id"],
           "changed_config_no_shared_global_ids": not (g1 & gb),
           "ids": {"A1": a1["run_id"], "A2": a2["run_id"], "B_target_length_50m": b["run_id"]},
           "config_sha256": {"A": a1["config_sha256"], "B": b["config_sha256"]},
           "segments": {"A": len(g1), "B": len(gb)}, "max_pings": a.max_pings}
    res["pass"] = all(res[k] for k in ("same_inputs_same_id", "same_inputs_same_outputs", "changed_config_new_id",
                                       "changed_config_no_shared_global_ids"))
    json.dump(res, open(os.path.join(os.path.dirname(os.path.normpath(a.out)), "identity.json"), "w"), indent=2)
    print(json.dumps(res))
    return 0 if res["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
