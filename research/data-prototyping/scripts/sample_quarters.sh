#!/bin/bash
cd ~/fannie_raw
for yq in "$@"; do
  y=${yq%:*}; q=${yq#*:}
  tag="${y}${q}"
  if [ -f "${tag}_sample.parquet" ]; then echo "$tag: sample exists, skipping"; continue; fi
  echo "== $tag"
  TOKEN=$(curl -s -X POST https://auth.pingone.com/4c2b23f9-52b1-4f8f-aa1f-1d477590770c/as/token \
    -u "$FNMA_CLIENT_ID:$FNMA_CLIENT_SECRET" \
    -H 'Content-type: application/x-www-form-urlencoded' \
    -d 'grant_type=client_credentials' | python3 -c 'import sys,json; print(json.load(sys.stdin)["access_token"])')
  RESP=$(curl -s "https://api.fanniemae.com/v1/sf-loan-performance-data/years/$y/quarters/$q" \
    -H "x-public-access-token: $TOKEN" -H "Accept: application/json")
  URL=$(echo "$RESP" | python3 -c 'import sys,json; print(json.load(sys.stdin)["lphResponse"][0]["s3Uri"])' 2>/dev/null)
  if [ -z "$URL" ]; then echo "$tag: no download link. Response: $RESP"; exit 1; fi
  curl -s -L -o "${tag}.zip" "$URL"
  unzip -o -q "${tag}.zip"
  csv=$(ls ${tag}*.csv | head -1)
  pipes=$(head -1 "$csv" | tr -cd '|' | wc -c | tr -d ' ')
  if [ "$pipes" -ne 113 ]; then echo "$tag: pipes=$pipes, stopping for review"; exit 1; fi
  python3 - "$csv" "$tag" <<'PY'
import sys, duckdb
csv, tag = sys.argv[1], sys.argv[2]
con = duckdb.connect(); con.execute("SET memory_limit='8GB'")
cols = {f"f{i}": "VARCHAR" for i in range(1, 115)}
src = f"read_csv('{csv}', delim='|', header=false, columns={cols}, all_varchar=true)"
con.execute(f"COPY (SELECT * FROM {src} WHERE hash(f2) % 5 = 0) TO '{tag}_sample.parquet' (FORMAT PARQUET)")
n = con.execute(f"SELECT count(DISTINCT f2) FROM read_parquet('{tag}_sample.parquet')").fetchone()[0]
full = con.execute(f"SELECT count(DISTINCT f2) FROM {src}").fetchone()[0]
share = n / full
print(f"{tag}: sampled {n:,} of {full:,} loans, share {share:.4f}")
sys.exit(0 if 0.19 <= share <= 0.21 else 1)
PY
  if [ $? -ne 0 ]; then echo "$tag: share out of range, stopping"; exit 1; fi
  rm -f "$csv"
  echo "$tag: done, full CSV removed, zip kept"
done
