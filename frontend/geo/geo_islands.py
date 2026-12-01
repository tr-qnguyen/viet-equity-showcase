import json, sys, urllib.request, urllib.parse, os
sys.stdout.reconfigure(encoding="utf-8")
out = sys.argv[1]
base = "https://raw.githubusercontent.com/thanglequoc/vietnamese-provinces-database/master/dataset-generation-scripts/resources/gis/geojson_11Mar2026/"
paths = ["21_đa_nang/wards/32_hoang_sa_đac_khu.geojson", "23_tinh_khanh_hoa/wards/59_truong_sa_đac_khu.geojson"]
for p in paths:
    data = urllib.request.urlopen(base + urllib.parse.quote(p), timeout=60).read()
    name = p.split("/")[-1]
    open(os.path.join(out, name), "wb").write(data)
    g = json.loads(data)
    feats = g["features"]
    xs = []; ys = []
    def walk(c, d):
        if d == 0: xs.append(c[0]); ys.append(c[1]); return
        for i in c: walk(i, d - 1)
    polys = 0
    for f in feats:
        geo = f["geometry"]
        depth = {"Polygon": 2, "MultiPolygon": 3}[geo["type"]]
        polys += 1 if geo["type"] == "Polygon" else len(geo["coordinates"])
        walk(geo["coordinates"], depth)
    print(name, "features", len(feats), "type", feats[0]["geometry"]["type"], "polys", polys, "verts", len(xs))
    print("  bbox lon %.2f..%.2f lat %.2f..%.2f" % (min(xs), max(xs), min(ys), max(ys)))
    print("  props", json.dumps(feats[0]["properties"], ensure_ascii=False))
