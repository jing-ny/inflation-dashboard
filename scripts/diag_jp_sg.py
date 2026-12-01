"""TEMP diagnostic (do not merge): e-Stat 2025-base CPI table + SingStat search."""
import json, os, requests
UA = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}
E = "https://api.e-stat.go.jp/rest/3.0/app/json"
app = os.environ.get("ESTAT_APP_ID")
print("== e-Stat, appId set:", bool(app))
if app:
    for kw in (None, "2025"):
        p = {"appId": app, "statsCode": "00200573", "lang": "E", "limit": "200"}
        if kw: p["searchWord"] = kw
        j = requests.get(f"{E}/getStatsList", params=p, headers=UA, timeout=60).json()
        t = (j.get("GET_STATS_LIST", {}).get("DATALIST_INF", {}) or {}).get("TABLE_INF", [])
        t = [t] if isinstance(t, dict) else t
        print(f"-- getStatsList searchWord={kw}: {len(t)} tables")
        for x in t:
            tt = x.get("TITLE"); tt = tt.get("$", "") if isinstance(tt, dict) else tt
            st = x.get("STATISTICS_NAME"); 
            print(f"  id={x.get('@id')} | {str(st)[:70]} | {str(tt)[:80]} | survey={x.get('SURVEY_DATE')} upd={x.get('UPDATED_DATE')}")
    def series(sid):
        p = {"appId": app, "statsDataId": sid, "lang": "E", "metaGetFlg": "Y", "cntGetFlg": "N",
             "cdArea": "00000", "cdCat01": "0001"}
        j = requests.get(f"{E}/getStatsData", params=p, headers=UA, timeout=60).json()
        sd = j.get("GET_STATS_DATA", {}).get("STATISTICAL_DATA", {})
        res = j.get("GET_STATS_DATA", {}).get("RESULT", {})
        tinf = sd.get("TABLE_INF", {})
        print(f"-- getStatsData {sid}: status={res.get('STATUS')} {res.get('ERROR_MSG')} title={json.dumps(tinf.get('TITLE'), ensure_ascii=False)[:120]} stat={json.dumps(tinf.get('STATISTICS_NAME'), ensure_ascii=False)[:120]}")
        cls = (sd.get("CLASS_INF", {}) or {}).get("CLASS_OBJ", [])
        cls = [cls] if isinstance(cls, dict) else cls
        tabs = {}
        for c in cls:
            items = c.get("CLASS", []); items = [items] if isinstance(items, dict) else items
            if c.get("@id") == "tab": tabs = {i.get("@code"): i.get("@name") for i in items}
            if c.get("@id") in ("cat01", "area"):
                print(f"   dim {c.get('@id')}: {[(i.get('@code'), i.get('@name')) for i in items][:5]}")
        print("   tabs:", tabs)
        v = (sd.get("DATA_INF", {}) or {}).get("VALUE", [])
        v = [v] if isinstance(v, dict) else v
        for tab in tabs:
            pts = sorted([(x.get("@time"), x.get("$")) for x in v if x.get("@tab") == tab])[-3:]
            print(f"   tab {tab} {tabs[tab]}: last {pts}")
    series("0003427113")
    m = requests.get(f"{E}/getMetaInfo", params={"appId": app, "statsDataId": "0004052037", "lang": "E"}, headers=UA, timeout=60).json()
    objs = (m.get("GET_META_INFO", {}).get("METADATA_INF", {}).get("CLASS_INF", {}) or {}).get("CLASS_OBJ", [])
    objs = [objs] if isinstance(objs, dict) else objs
    for o in objs:
        cs = o.get("CLASS", []); cs = [cs] if isinstance(cs, dict) else cs
        print(f"-- meta 0004052037 dim {o.get('@id')} {o.get('@name')} n={len(cs)} first={[(c.get('@code'), c.get('@name')) for c in cs[:4]]}")
    series("0004052037")
    for sid in os.environ.get("DIAG_SIDS", "").split():
        series(sid)
