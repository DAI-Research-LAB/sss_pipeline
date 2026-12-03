"""Retrieval latency: GeoJSON index (load + in-memory queries) vs SQLite with an R*Tree (reviewer R2.1, R4.4).

Operations: by_id, bbox, time, product_discovery, lineage_traversal (product -> segment -> ping rows ->
raw-array files exist -> source checksum). Measured on each real run and on synthetic indexes of exactly
N segments built by copying the first run's segments with geometry shifted by whole multiples of its extent
and time by whole multiples of its duration (copies are labelled synthetic; products stay references).
  python bench_retrieval.py ../../runs/NBP0505 ../../runs/NBP1001 [--scales 1000 10000 100000] [--repeat 50]
  python bench_retrieval.py ../../runs/NBP0505 --selftest
Writes runs/bench/retrieval.json (median/p95 ms per backend, index, operation; load/open time; size on disk).
"""
import argparse
import csv
import json
import os
import shutil
import sqlite3
import statistics
import sys
import time
from datetime import datetime

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
OPS = ("by_id", "bbox", "time", "product_discovery", "lineage_traversal")


def epoch(s):
    return datetime.fromisoformat(s).timestamp()


def load_run(run):
    g = json.load(open(os.path.join(run, "sss_index.geojson"), encoding="utf-8"))
    segs = [f for f in g["features"] if f["properties"]["kind"] == "segment"]
    return {"name": os.path.basename(os.path.normpath(run)), "dir": os.path.abspath(run), "features": segs}


def scaled(base, n):
    """Exactly n segment features: copy k of base segment j gets geometry + k*extent (on a grid) and time + k*duration."""
    feats = base["features"]
    xy = np.array([c for f in feats for c in f["geometry"]["coordinates"]])
    dx, dy = np.ptp(xy[:, 0]) or 1e-3, np.ptp(xy[:, 1]) or 1e-3
    t0 = min(epoch(f["properties"]["time_start"]) for f in feats)
    dur = max(epoch(f["properties"]["time_end"]) for f in feats) - t0 + 1
    for i in range(n):
        k, f = divmod(i, len(feats))
        f = feats[f]
        sx, sy = (k % 64) * dx, (k // 64) * dy
        p = dict(f["properties"], segment_id=f"syn_{i:07d}", source_segment=f["properties"]["segment_id"],
                 synthetic=True, run=base["dir"],
                 t0=epoch(f["properties"]["time_start"]) + k * dur, t1=epoch(f["properties"]["time_end"]) + k * dur)
        yield {"type": "Feature", "properties": p,
               "geometry": {"type": "LineString", "coordinates": [[x + sx, y + sy] for x, y in f["geometry"]["coordinates"]]}}


def real(r):
    for f in r["features"]:
        p = dict(f["properties"], run=r["dir"], synthetic=False,
                 t0=epoch(f["properties"]["time_start"]), t1=epoch(f["properties"]["time_end"]))
        yield {"type": "Feature", "properties": p, "geometry": f["geometry"]}


def ping_paths(run_dir):
    with open(os.path.join(run_dir, "pings.csv"), encoding="utf-8") as fh:
        return [row["raw_array_path"] for row in csv.DictReader(fh)]


def write_stores(feats, tmp):
    """Write the GeoJSON index and the SQLite database for one index; return their paths and the run dirs used."""
    os.makedirs(tmp, exist_ok=True)
    gj, db = os.path.join(tmp, "index.geojson"), os.path.join(tmp, "index.sqlite")
    if os.path.exists(db):
        os.remove(db)
    con = sqlite3.connect(db)
    con.executescript("""
        CREATE TABLE segments(id TEXT PRIMARY KEY, run TEXT, ping_start INT, ping_end INT, t0 REAL, t1 REAL,
                              source_sha256 TEXT, synthetic INT);
        CREATE TABLE products(seg_id TEXT, variant TEXT, path TEXT, PRIMARY KEY(seg_id, variant)) WITHOUT ROWID;
        CREATE TABLE pings(run TEXT, ping_id INT, raw_array_path TEXT, PRIMARY KEY(run, ping_id)) WITHOUT ROWID;
        CREATE VIRTUAL TABLE seg_rt USING rtree(rid, minx, maxx, miny, maxy);
        CREATE VIRTUAL TABLE seg_tt USING rtree(rid, t0, t1);""")
    runs = set()
    with open(gj, "w", encoding="utf-8") as fh:
        fh.write('{"type": "FeatureCollection", "features": [\n')
        for i, f in enumerate(feats):
            p, c = f["properties"], np.array(f["geometry"]["coordinates"])
            fh.write((",\n" if i else "") + json.dumps(f, separators=(",", ":")))
            runs.add(p["run"])
            con.execute("INSERT INTO segments VALUES (?,?,?,?,?,?,?,?)", (p["segment_id"], p["run"], p["ping_start"],
                        p["ping_end"], p["t0"], p["t1"], p["source_sha256"], int(p["synthetic"])))
            rid = con.execute("SELECT last_insert_rowid()").fetchone()[0]
            con.execute("INSERT INTO seg_rt VALUES (?,?,?,?,?)", (rid, c[:, 0].min(), c[:, 0].max(), c[:, 1].min(), c[:, 1].max()))
            con.execute("INSERT INTO seg_tt VALUES (?,?,?)", (rid, p["t0"], p["t1"]))
            con.executemany("INSERT INTO products VALUES (?,?,?)", [(p["segment_id"], v, q) for v, q in p["products"].items()])
        fh.write("\n]}\n")
    for r in runs:
        con.executemany("INSERT INTO pings VALUES (?,?,?)", [(r, i, q) for i, q in enumerate(ping_paths(r))])
    con.commit()
    con.close()
    return gj, db


class GeoJSONStore:
    """The index as published: one GeoJSON file plus pings.csv, loaded into memory and queried with NumPy."""

    def __init__(self, path):
        feats = json.load(open(path, encoding="utf-8"))["features"]
        self.props = [f["properties"] for f in feats]
        self.by = {p["segment_id"]: p for p in self.props}
        self.ids = np.array([p["segment_id"] for p in self.props])
        b = np.array([(c[:, 0].min(), c[:, 0].max(), c[:, 1].min(), c[:, 1].max())
                      for c in (np.asarray(f["geometry"]["coordinates"]) for f in feats)])
        self.minx, self.maxx, self.miny, self.maxy = b.T
        self.t0 = np.array([p["t0"] for p in self.props])
        self.t1 = np.array([p["t1"] for p in self.props])
        self.pings = {r: ping_paths(r) for r in {p["run"] for p in self.props}}

    def by_id(self, sid):
        p = self.by[sid]
        return (p["segment_id"], p["ping_start"], p["ping_end"], p["source_sha256"])

    def bbox(self, x0, x1, y0, y1):
        m = (self.minx <= x1) & (self.maxx >= x0) & (self.miny <= y1) & (self.maxy >= y0)
        return sorted(self.ids[m].tolist())

    def time(self, a, b):
        return sorted(self.ids[(self.t0 <= b) & (self.t1 >= a)].tolist())

    def product_discovery(self, sid):
        return sorted(self.by[sid]["products"].items())

    def lineage_traversal(self, sid, variant):
        p = self.by[sid]
        product = p["products"][variant]
        raw = self.pings[p["run"]][p["ping_start"]:p["ping_end"] + 1]
        ok = sum(os.path.exists(os.path.join(p["run"], q)) for q in raw)
        return (product, p["segment_id"], ok, len(raw), p["source_sha256"])


class SQLiteStore:
    def __init__(self, path):
        self.con = sqlite3.connect(path)
        self.con.execute("SELECT 1 FROM segments LIMIT 1").fetchone()

    def by_id(self, sid):
        return self.con.execute("SELECT id, ping_start, ping_end, source_sha256 FROM segments WHERE id=?", (sid,)).fetchone()

    def bbox(self, x0, x1, y0, y1):
        return sorted(r[0] for r in self.con.execute(
            "SELECT s.id FROM seg_rt r JOIN segments s ON s.rowid = r.rid "
            "WHERE r.minx <= ? AND r.maxx >= ? AND r.miny <= ? AND r.maxy >= ?", (x1, x0, y1, y0)))

    def time(self, a, b):
        # R*Tree stores 32-bit floats rounded outward: candidates are a superset, exact times filter them
        return sorted(r[0] for r in self.con.execute(
            "SELECT s.id FROM seg_tt r JOIN segments s ON s.rowid = r.rid "
            "WHERE r.t0 <= ? AND r.t1 >= ? AND s.t0 <= ? AND s.t1 >= ?", (b, a, b, a)))

    def product_discovery(self, sid):
        return sorted(self.con.execute("SELECT variant, path FROM products WHERE seg_id=?", (sid,)).fetchall())

    def lineage_traversal(self, sid, variant):
        product, run, a, b, sha = self.con.execute(
            "SELECT p.path, s.run, s.ping_start, s.ping_end, s.source_sha256 FROM products p "
            "JOIN segments s ON s.id = p.seg_id WHERE p.seg_id=? AND p.variant=?", (sid, variant)).fetchone()
        raw = [r[0] for r in self.con.execute(
            "SELECT raw_array_path FROM pings WHERE run=? AND ping_id BETWEEN ? AND ? ORDER BY ping_id", (run, a, b))]
        ok = sum(os.path.exists(os.path.join(run, q)) for q in raw)
        return (product, sid, ok, len(raw), sha)


def queries(store, n, seed):
    """n random arguments per operation, drawn from the GeoJSON store's contents (seed fixed)."""
    rng = np.random.default_rng(seed)
    P = store.props
    pick = [P[i] for i in rng.integers(0, len(P), n)]
    pad = 0.001                                           # about 100 m in latitude
    return {
        "by_id": [(p["segment_id"],) for p in pick],
        "bbox": [(store.minx[i] - pad, store.maxx[i] + pad, store.miny[i] - pad, store.maxy[i] + pad)
                 for i in rng.integers(0, len(P), n)],
        "time": [(store.t0[i], store.t0[i] + 600.0) for i in rng.integers(0, len(P), n)],
        "product_discovery": [(p["segment_id"],) for p in pick],
        "lineage_traversal": [(p["segment_id"], "rms_flat") for p in pick],
    }


def timed(fn, args):
    ms = []
    for a in args:
        t = time.perf_counter()
        fn(*a)
        ms.append((time.perf_counter() - t) * 1e3)
    ms.sort()
    return {"median_ms": round(statistics.median(ms), 4), "p95_ms": round(ms[int(0.95 * (len(ms) - 1))], 4)}


def bench(feats, tmp, repeat, synthetic):
    gj, db = write_stores(feats, tmp)
    t = time.perf_counter()
    G = GeoJSONStore(gj)
    load_g = time.perf_counter() - t
    t = time.perf_counter()
    S = SQLiteStore(db)
    open_s = time.perf_counter() - t
    Q = queries(G, repeat, 0)
    out = {"n_segments": len(G.props), "synthetic": synthetic}
    for name, store, ld, path in (("geojson", G, load_g, gj), ("sqlite_rtree", S, open_s, db)):
        r = {"load_ms": round(ld * 1e3, 2), "size_mb": round(os.path.getsize(path) / 1e6, 2)}
        for op in OPS:
            r[op] = timed(getattr(store, op), Q[op])
        out[name] = r
    S.con.close()
    return out, G, S, gj, db


def selftest(base, tmp):
    for n in (1000, 2500):
        feats = list(scaled(base, n))
        ids = [f["properties"]["segment_id"] for f in feats]
        assert len(feats) == n and len(set(ids)) == n, "synthetic count or ids"
        assert all(f["properties"]["synthetic"] for f in feats)
    _, G, _, gj, db = bench(scaled(base, 1000), tmp, 5, True)
    S = SQLiteStore(db)
    Q = queries(G, 20, 1)
    for op in OPS:
        for a in Q[op]:
            g, s = getattr(G, op)(*a), getattr(S, op)(*a)
            assert list(g) == list(s), (op, a, g, s)
    lin = G.lineage_traversal(*Q["lineage_traversal"][0])
    assert lin[2] == lin[3] > 0, "raw arrays must resolve"
    S.con.close()
    print("selftest ok: synthetic counts exact, ids unique, backends agree on 20 queries x 5 operations")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", nargs="+")
    ap.add_argument("--scales", type=int, nargs="+", default=[1000, 10000, 100000])
    ap.add_argument("--repeat", type=int, default=50)
    ap.add_argument("--out", default=os.path.join(HERE, "..", "..", "runs", "bench", "retrieval.json"))
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    runs = [load_run(r) for r in a.runs]
    tmp = os.path.join(os.path.dirname(os.path.abspath(a.out)), "_retrieval_tmp")
    try:
        if a.selftest:
            selftest(runs[0], tmp)
            return 0
        res = {"repeat": a.repeat, "seed": 0, "synthetic_base": runs[0]["name"], "python": sys.version.split()[0],
               "sqlite": sqlite3.sqlite_version, "indexes": {}}
        for r in runs:
            res["indexes"][r["name"]] = bench(real(r), tmp, a.repeat, False)[0]
            print(r["name"], json.dumps(res["indexes"][r["name"]]))
        for n in a.scales:
            res["indexes"][str(n)] = bench(scaled(runs[0], n), tmp, a.repeat, True)[0]
            print(n, json.dumps(res["indexes"][str(n)]))
        json.dump(res, open(a.out, "w", encoding="utf-8"), indent=1)
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
