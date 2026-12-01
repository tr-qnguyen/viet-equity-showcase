import json, sys, urllib.request, urllib.parse, os
out = sys.argv[1]
tree = json.load(open(sys.argv[2], encoding="utf-8"))["tree"]
base = "https://raw.githubusercontent.com/thanglequoc/vietnamese-provinces-database/master/"
for x in tree:
    p = x["path"]
    if p.endswith("/province.geojson"):
        slug = p.split("/")[-2]
        url = base + urllib.parse.quote(p)
        data = urllib.request.urlopen(url, timeout=60).read()
        open(os.path.join(out, slug + ".geojson"), "wb").write(data)
print("done")
