#!/usr/bin/env bash
# Reproduce every run and measurement reported in the paper (v1.2.0); each dataset is run twice and compared.
# Usage: bash run_all.sh <python> <dataset_dir> <out_dir>   (dataset_dir holds the XTF files)
set -e
PY=${1:-python}; D=${2:-../SSS_Research_Code/dataset}; OUT=${3:-../runs}
export SOURCE_DATE_EPOCH=1792972800          # 2026-10-26T00:00:00Z: fixed metadata date for byte-identical reruns
declare -A XTF=( [NBP0505]="NBP050501A.XTF" [NBP1001]="SS01 snip 2030 to 2045.XTF"
                 [USGS2015]="usgs_2015-315-FA/15CCT03_SSS_150530144700.xtf" [CHONBURI2024]="5.XTF" )
declare -A DOI=( [NBP0505]="https://doi.org/10.1594/IEDA/306159" [NBP1001]="https://doi.org/10.1594/IEDA/316265"
                 [USGS2015]="https://doi.org/10.5066/P9374DKQ" )
[ -f "$D/SS01-snip-2030-to-2045.XTF" ] && XTF[NBP1001]="SS01-snip-2030-to-2045.XTF"   # MGDS name
DS=(NBP0505 NBP1001)
[ -f "$D/${XTF[USGS2015]}" ] && DS+=(USGS2015)
[ -f datasets.local.json ] && [ -f "$D/${XTF[CHONBURI2024]}" ] && DS+=(CHONBURI2024)   # self-collected, not public

$PY test_sss_pipeline.py
for ds in "${DS[@]}"; do
  for dir in "$OUT/$ds" "$OUT/_repeat/$ds"; do
    dsf=datasets.json; [ $ds = CHONBURI2024 ] && dsf=datasets.local.json      # self-collected: described locally
    $PY -u sss_pipeline.py --xtf "$D/${XTF[$ds]}" --dataset $ds --datasets $dsf --out "$dir" --force | grep -v "preview + "
  done
  $PY to_stac.py "$OUT/$ds" --license CC-BY-NC-SA-4.0 ${DOI[$ds]:+--source-href ${DOI[$ds]}}
  $PY paper_numbers.py "$OUT/$ds"
done
RUNS=(); for ds in "${DS[@]}"; do RUNS+=("$OUT/$ds"); done
N="$D/${XTF[NBP0505]}"
$PY check_unsupported.py "$N" "$OUT/unsupported"
$PY check_identity.py --xtf "$N" --dataset NBP0505
$PY check_resume.py --xtf "$N" --dataset NBP0505
$PY profile_stages.py --xtf "$N" --dataset NBP0505
$PY bench_retrieval.py "${RUNS[@]}" --selftest
$PY bench_retrieval.py "${RUNS[@]}"
$PY storage_report.py "${RUNS[@]}"
$PY build_dataset.py "${RUNS[@]}" --selftest
$PY - "$OUT" "${DS[@]}" <<'EOF'
import json, sys
out, res = sys.argv[1], {}
for ds in sys.argv[2:]:
    a = json.load(open(f"{out}/{ds}/run_record.json")); b = json.load(open(f"{out}/_repeat/{ds}/run_record.json"))
    res[ds] = {"run_id_identical": a["run_id"] == b["run_id"],
               "outputs_identical": a["outputs_sha256"] == b["outputs_sha256"],
               "products_identical": a["products_tree_sha256"] == b["products_tree_sha256"],
               "timings_run_s": a["timings_s"], "timings_repeat_s": b["timings_s"]}
json.dump(res, open(f"{out}/reproducibility.json", "w"), indent=2)
print(json.dumps({k: {x: y for x, y in v.items() if not x.startswith("timings")} for k, v in res.items()}, indent=2))
EOF
