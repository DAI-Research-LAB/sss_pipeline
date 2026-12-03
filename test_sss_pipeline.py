"""Self-checks for the logic the paper relies on. Run: python test_sss_pipeline.py"""
import types

import numpy as np

import sss_pipeline as sp

P = {"target_length_m": 75.0, "time_gap_s": 10.0, "jump_m": 30.0, "stall_eps_m": 0.02,
     "stall_max_run": 400, "max_pings": 2000}


def straight(n, step=1.0, dt=0.1):
    return np.arange(n) * dt, np.arange(n) * step, np.zeros(n)


def test_coordinates_not_scaled():
    # the old parser divided by NavUnits (3); degrees must pass through unchanged
    assert sp.to_latlon(100.798, 12.950, sp.NAV_LATLON) == (12.950, 100.798)


def test_segment_length_split():
    t, x, y = straight(301)                       # 300 m at 1 m spacing
    assert sp.segment(t, x, y, P) == [(0, 75), (76, 151), (152, 227), (228, 300)]


def test_time_gap_and_jump_split():
    t, x, y = straight(50)
    t[25:] += 20                                  # 20 s gap > 10 s
    assert sp.segment(t, x, y, P) == [(0, 24), (25, 49)]
    t, x, y = straight(50)
    x[25:] += 100                                 # 100 m jump > 30 m
    assert sp.segment(t, x, y, P) == [(0, 24), (25, 49)]


def test_stall_and_max_size_split():
    n = 500
    t, x, y = straight(n, step=0.0)               # stationary: stall run exceeds 400
    assert sp.segment(t, x, y, P)[0] == (0, 400)
    t, x, y = straight(2500, step=0.03)
    segs = sp.segment(t, x, y, P)
    assert segs[0] == (0, 1999) and all(b - a + 1 <= 2000 for a, b in segs)


def test_ground_range():
    r = np.array([5.0, 10.0, 0.0])
    g = sp.ground_range(r, 6.0, "flat")
    assert np.allclose(g, [5.0, 8.0, 0.0])        # r < h falls back to r; 10 -> sqrt(100-36) = 8
    assert np.allclose(sp.ground_range(r, 6.0, "none"), r)


def test_fusion_rules():
    acc = {"n": np.array([[2.0, 0.0]]), "sum": np.array([[6.0, 0]]), "sumsq": np.array([[20.0, 0]]),
           "wsum": np.array([[1.0, 0]]), "wval": np.array([[2.5, 0]]), "max": np.array([[4.0, -np.inf]])}
    assert sp.fuse(acc, "mean")[0, 0] == 3.0 and np.isnan(sp.fuse(acc, "mean")[0, 1])
    assert np.isclose(sp.fuse(acc, "rms")[0, 0], np.sqrt(10.0))
    assert sp.fuse(acc, "max")[0, 0] == 4.0 and sp.fuse(acc, "distance")[0, 0] == 2.5


def test_metrics():
    I = np.array([[0.0, 1.0], [0.0, 1.0]])
    n = np.array([[1, 2], [1, 1]])
    m = sp.metrics(I, n)
    assert np.isclose(m["entropy"], 1.0) and m["coverage"] == 1.0
    assert m["overlap_ratio"] == 0.25 and m["mean_overlap_count"] == 2.0
    assert np.isclose(m["spatial_frequency"], 1.0)   # RF = 1 (all horizontal diffs 1), CF = 0


def test_fill_rows():
    rows, idx = sp.fill_rows(np.array([10, 12, 13, 40]))       # gap 2 filled, gap 27 (> 8) not filled
    assert rows.tolist() == [10, 11, 12, 13, 40] and idx.tolist() == [0, 0, 1, 2, 3]
    rows, _ = sp.fill_rows(np.array([10, 8]))                  # port side: rows decrease with range
    assert rows.tolist() == [10, 9, 8]


def test_nadir_detection():
    # OTech-like port profile: rises, water-column minimum near the end, bright nadir echo in the last bin
    port = np.r_[np.linspace(190, 575, 70), np.linspace(520, 60, 25), [300] * 5]
    stbd = np.r_[[230, 50, 60], np.linspace(240, 790, 20), np.linspace(780, 270, 77)]
    assert sp.nadir_at_start(port) is False and sp.nadir_at_start(stbd) is True


def test_reproducible_timestamp(monkeypatch=None):
    import os
    os.environ["SOURCE_DATE_EPOCH"] = "0"
    try:
        assert sp.now_utc() == "1970-01-01T00:00:00+00:00"
    finally:
        del os.environ["SOURCE_DATE_EPOCH"]


def test_repair_pads_channel_info():
    fh = types.SimpleNamespace(sonar_info=[types.SimpleNamespace(k=i) for i in range(4)])
    assert sp.pad_sonar_info(fh, 5) == 1 and len(fh.sonar_info) == 5 and fh.sonar_info[4].k == 3


def test_run_id_stable_and_sensitive():
    import copy
    sha = "ab" * 32
    rid = sp.run_identity(sha, sp.CONFIG, None)["run_id"]
    assert rid == sp.run_identity(sha, copy.deepcopy(sp.CONFIG), None)["run_id"]          # same inputs, same id
    assert len(rid) == 16 and all(c in "0123456789abcdef" for c in rid)
    cfg = copy.deepcopy(sp.CONFIG); cfg["segment"]["target_length_m"] = 50.0
    assert sp.run_identity(sha, cfg, None)["run_id"] != rid                              # config change
    assert sp.run_identity(sha, sp.CONFIG, 2000)["run_id"] != rid                        # ping limit change
    assert sp.run_identity("cd" * 32, sp.CONFIG, None)["run_id"] != rid                  # source change
    assert sp.run_identity(sha, sp.CONFIG, None, version="9.9.9")["run_id"] != rid       # version change


def test_resources_shape():
    c = sp.process_counters()
    assert c["peak_mb"] > 0 and c["read_mb"] >= 0 and c["written_mb"] >= 0


def test_atomic_write_no_partial():
    import os
    import tempfile
    d = tempfile.mkdtemp()
    p = os.path.join(d, "x.json")
    try:
        with sp.atomic(p) as t, open(t, "w") as f:
            f.write('{"half": ')
            raise RuntimeError("writer failed partway")
    except RuntimeError:
        pass
    assert not os.path.exists(p) and os.listdir(d) == []          # no final file, no .tmp- left behind
    sp.write_json(p, {"a": 1})
    assert sp.json.load(open(p)) == {"a": 1} and os.listdir(d) == ["x.json"]


def test_marker_rejects_changed_file():
    import os
    import tempfile
    out = tempfile.mkdtemp()
    sp.write_json(os.path.join(out, "previews", "seg_000000.json"), {"v": 1})
    rel = "previews/seg_000000.json"
    sp.write_json(os.path.join(out, "_progress", "seg_000000.json"),
                  {"run_id": "r1", "files": {rel: sp.sha256(os.path.join(out, rel))}})
    assert sp.segment_done(out, "seg_000000", "r1") is not None
    assert sp.segment_done(out, "seg_000000", "r2") is None          # marker of another run
    sp.write_json(os.path.join(out, rel), {"v": 2})                    # file changed after the marker
    assert sp.segment_done(out, "seg_000000", "r1") is None


def test_sss_schema_rejects_bad_fields():
    import copy
    import json
    import os
    import jsonschema
    schema = json.load(open(os.path.join(os.path.dirname(__file__), "schema", "sss-extension.json"), encoding="utf-8"))
    ok = {"type": "Feature", "stac_extensions": [schema["$id"]], "assets": {"rms_flat": {"sss:fusion": "rms"}},
          "properties": {"sss:ping_start": 0, "sss:ping_end": 222, "sss:n_pings": 223, "sss:length_m": 76.1,
                         "sss:source_sha256": "ab" * 32, "sss:ingestion_class": "standard",
                         "sss:run_id": "5539fe51817fc5f0", "sss:global_id": "5539fe51817fc5f0/seg_000000"}}
    v = jsonschema.Draft7Validator(schema)
    assert v.is_valid(ok)
    for path, bad in ((("properties", "sss:ingestion_class"), "guessed"), (("properties", "sss:run_id"), "XYZ"),
                      (("properties", "sss:n_pings"), 0), (("assets", "rms_flat", "sss:fusion"), "median"),
                      (("properties", "sss:unknown"), 1)):
        d = copy.deepcopy(ok)
        tgt = d
        for k in path[:-1]:
            tgt = tgt[k]
        tgt[path[-1]] = bad
        assert not v.is_valid(d), path
    d = copy.deepcopy(ok); d["stac_extensions"] = []                 # schema URL must be declared
    assert not v.is_valid(d)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
