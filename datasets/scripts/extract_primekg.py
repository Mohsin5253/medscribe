"""Extract drug -> disease 'indication' edges from PrimeKG kg.csv."""
import sys
import pandas as pd

src, out = sys.argv[1], sys.argv[2]
cols = ["relation", "x_id", "x_type", "x_name", "x_source", "y_id", "y_type", "y_name", "y_source"]
parts = []
for ch in pd.read_csv(src, usecols=cols, dtype=str, chunksize=1_000_000):
    parts.append(ch[ch.relation == "indication"])
df = pd.concat(parts)
# PrimeKG stores each edge in both directions; keep drug -> disease
df = df[(df.x_type == "drug") & (df.y_type == "disease")]
rows = []
for r in df.itertuples():
    # MONDO_grouped ids look like "1234_5678"; one disease node may stand for several MONDO terms
    ids = [f"MONDO:{int(i):07d}" for i in r.y_id.split("_")] if r.y_source.startswith("MONDO") else []
    rows.append({
        "drugbank_id": r.x_id, "drug_name": r.x_name,
        "primekg_disease_name": r.y_name, "mondo_ids": " | ".join(ids), "y_source": r.y_source,
    })
pd.DataFrame(rows).drop_duplicates().to_csv(out, index=False)
print(len(rows), "indication edges;", df.y_name.nunique(), "diseases;", df.x_id.nunique(), "drugs")
print(df.y_source.value_counts().to_dict())
