"""Storage overhead of a run relative to its source XTF (reviewer R2.m4).

Bytes per category (raw arrays, previews, each mosaic variant as png and npy grid, viewer copies, metadata,
index + manifests + CSVs, STAC, figures), the ratio to the source size recorded at ingestion, and the
store-versus-regenerate trade-off for one variant (mean size of a variant vs its share of product time).
  python storage_report.py ../../runs/NBP0505 ../../runs/NBP1001 ../../runs/CHONBURI2024
Writes runs/bench/storage.json.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def size(path, ext=None):
    return sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(path) for f in fs
               if ext is None or f.endswith(ext))


def report(run):
    rec = json.load(open(os.path.join(run, "run_record.json"), encoding="utf-8"))
    src = rec["ingestion"]["source_bytes"]
    cat = {"raw_arrays": size(os.path.join(run, "raw_arrays")), "previews": size(os.path.join(run, "previews")),
           "viewer": size(os.path.join(run, "viewer")), "metadata": size(os.path.join(run, "metadata")),
           "stac": size(os.path.join(run, "stac"))}
    mos = os.path.join(run, "mosaics")
    variants = sorted(os.listdir(mos))
    for v in variants:
        cat[f"{v}_png"] = size(os.path.join(mos, v), ".png")
        cat[f"{v}_npy"] = size(os.path.join(mos, v), ".npy")
    top = [f for f in os.listdir(run) if os.path.isfile(os.path.join(run, f))]
    cat["figures"] = sum(os.path.getsize(os.path.join(run, f)) for f in top if f.startswith("fig_"))
    cat["index_manifests_csv"] = sum(os.path.getsize(os.path.join(run, f)) for f in top if not f.startswith("fig_"))
    total = sum(cat.values())
    per_variant = sum(cat[f"{v}_png"] + cat[f"{v}_npy"] for v in variants) / len(variants)
    # ponytail: regeneration time = product stage time shared equally over variants + preview; per-stage
    # timing per variant is not recorded, so this is an average, not a measurement of one variant.
    regen_s = rec["timings_s"]["5-7_products_metrics"] / (len(variants) + 1)
    mb = {k: round(b / 1e6, 2) for k, b in cat.items()}
    return {"source_mb": round(src / 1e6, 2), "total_mb": round(total / 1e6, 2),
            "ratio_to_source": round(total / src, 2),
            "ratio_without_figures_viewer": round((total - cat["figures"] - cat["viewer"]) / src, 2),
            "raw_arrays_ratio": round(cat["raw_arrays"] / src, 2),
            "grids_share": round(sum(cat[f"{v}_npy"] for v in variants) / total, 3),
            "n_variants": len(variants), "variant_mean_mb": round(per_variant / 1e6, 2),
            "variant_ratio_to_source": round(per_variant / src, 3), "variant_regen_s": round(regen_s, 1),
            "categories_mb": mb}


def main(runs):
    out = {os.path.basename(os.path.normpath(r)): report(r) for r in runs}
    p = os.path.join(HERE, "..", "..", "runs", "bench", "storage.json")
    json.dump(out, open(p, "w", encoding="utf-8"), indent=1)
    for k, v in out.items():
        assert abs(sum(v["categories_mb"].values()) - v["total_mb"]) < 0.1, k   # categories partition the run
        print(k, {x: v[x] for x in v if x != "categories_mb"})
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
