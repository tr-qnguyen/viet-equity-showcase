import json, sys, glob, os, re, unicodedata, hashlib
sys.stdout.reconfigure(encoding="utf-8")
SP = sys.argv[1]

def norm(s):
    s = s.replace("đ", "d").replace("Đ", "D")
    s = unicodedata.normalize("NFD", s)
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()

seed = re.findall(r"\('(\d+)', '([^']+)'\)", open(os.path.join(SP, "provinces_seed.sql"), encoding="utf-8").read())
assert len(seed) == 34, len(seed)
# Wikipedia (Oct 2026) lists these three as municipalities; the repo seed still says "Tinh". Flagged in the report; type patched here only.
UPGRADED = {"Bắc Ninh", "Quảng Ninh", "Đồng Nai"}
by_key = {}
for code, name in seed:
    base = re.sub(r"^(Thành phố|Tỉnh) ", "", name)
    kind = "city" if (name.startswith("Thành phố") or base in UPGRADED) else "province"
    by_key[norm(base)] = {"code": code, "name": base, "kind": kind}

feats = []
used = set()
for f in sorted(glob.glob(os.path.join(SP, "geo_data", "*.geojson"))):
    slug = os.path.basename(f)[:-8]
    key = norm(re.sub(r"^\d+_", "", slug).replace("tinh_", "", 1) if slug.split("_", 1)[1].startswith("tinh_") else re.sub(r"^\d+_", "", slug))
    aliases = {"thu do ha noi": "ha noi", "hue": "hue"}
    key = aliases.get(key, key)
    meta = by_key.get(key)
    if meta is None:
        raise SystemExit("no name match for " + slug + " -> " + key)
    used.add(key)
    g = json.load(open(f, encoding="utf-8"))["features"][0]
    feats.append({"type": "Feature", "properties": dict(meta), "geometry": g["geometry"]})
assert len(used) == 34, len(used)

islands = [
    ("Hoàng Sa", "hoang-sa", "48", "Thành phố Đà Nẵng", "32_hoang_sa_đac_khu.geojson"),
    ("Trường Sa", "truong-sa", "56", "Tỉnh Khánh Hòa", "59_truong_sa_đac_khu.geojson"),
]
for name, kid, parent, parent_name, fn in islands:
    g = json.load(open(os.path.join(SP, "geo_islands", fn), encoding="utf-8"))["features"][0]
    feats.append({"type": "Feature", "properties": {"code": kid, "name": name, "kind": "archipelago", "parent": parent, "parentName": parent_name}, "geometry": g["geometry"]})

out = {"type": "FeatureCollection", "features": feats}
p = os.path.join(SP, "vn_merged.geojson")
json.dump(out, open(p, "w", encoding="utf-8"), ensure_ascii=False)
print("features", len(feats), "bytes", os.path.getsize(p))
print(sorted((x["properties"]["kind"], x["properties"]["name"]) for x in feats if x["properties"]["kind"] == "city"))
print("provinces:", sum(1 for x in feats if x["properties"]["kind"] == "province"), "cities:", sum(1 for x in feats if x["properties"]["kind"] == "city"))
