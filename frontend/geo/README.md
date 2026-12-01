# Vietnam map data

`public/data/vn-provinces.json` = 34 province-level units (25 provinces + 9 municipalities) plus the Hoàng Sa and Trường Sa archipelagos (separate features, drawn in insets).

Source: boundary geometry of the *Vietnam Administrative Units Reference Map* (https://sapnhap.bando.com.vn, Vietnam Natural Resources, Environment and Cartography Publishing House, Ministry of Agriculture and Environment), as packaged by https://github.com/thanglequoc/vietnamese-provinces-database (MIT, snapshot `geojson_11Mar2026`). MIT covers that repository; the licence terms of the original publisher were not separately confirmed: check them before any public release.

Processing (coordinates are not edited by hand):
1. `geo_fetch.py` downloads the 34 `province.geojson` files; `geo_islands.py` downloads the two special-zone files (`32_hoang_sa_đac_khu`, `59_truong_sa_đac_khu`); the province files do not contain the archipelagos.
2. `geo_merge.py` attaches official names / codes (from the repo's province seed). Bắc Ninh, Quảng Ninh and Đồng Nai are typed "city" because Wikipedia (Oct 2026) lists nine municipalities; the repo seed still says "Tỉnh". Boundaries are unchanged. Confirm against the resolution text.
3. `npx mapshaper vn_merged.geojson -simplify visvalingam 25% keep-shapes -o vn-provinces.json format=geojson precision=0.0005` (mapshaper is a one-off tool, not a dependency). Source merged file sha256 starts `342742fe9a5f…`, output `75b90bb00cce…`. mapshaper reported 43 intersections it could not repair after simplification (cosmetic).
