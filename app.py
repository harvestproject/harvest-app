import streamlit as st
import pandas as pd
import requests
import folium
from streamlit_folium import st_folium
from datetime import datetime, timezone, timedelta

st.set_page_config(page_title="חיזוי קטיף - הצלת מזון", layout="wide", initial_sidebar_state="collapsed")

st.markdown("""
<style>
.main, .stApp { direction: rtl; text-align: right; }
section[data-testid="stSidebar"] { display: none !important; }
button[kind="header"] { display: none !important; }
div[data-testid="stMetricValue"] { font-size: 1.4rem; }
div[data-testid="stDataFrame"], div[data-testid="stDataFrame"] * {
    direction: ltr !important;
    text-align: left !important;
}
</style>
""", unsafe_allow_html=True)

st.title("🚜 חיזוי חלונות קטיף (הצלת מזון)")

AUTH_URL = "https://identity.dataspace.copernicus.eu/auth/realms/CDSE/protocol/openid-connect/token"
STATS_URL = "https://sh.dataspace.copernicus.eu/api/v1/statistics"
WEATHER_URL = "https://archive-api.open-meteo.com/v1/archive"
SATELLITE_TILES = "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"

MODELS = {
    "עגבניות": {"base": 10.0, "gdd_min": 1250, "gdd_max": 1450},
    "תפוחי אדמה": {"base": 7.0, "gdd_min": 1400, "gdd_max": 1650},
    "גזר": {"base": 5.0, "gdd_min": 1100, "gdd_max": 1350},
    "אבטיח": {"base": 12.0, "gdd_min": 1100, "gdd_max": 1300},
    "פלפל": {"base": 10.0, "gdd_min": 1300, "gdd_max": 1550},
    "חציל": {"base": 11.0, "gdd_min": 1350, "gdd_max": 1600},
    "כרוב": {"base": 5.0, "gdd_min": 1050, "gdd_max": 1250},
    "אבוקדו": {"base": 12.0, "gdd_min": 2100, "gdd_max": 2500},
    "הדרים": {"base": 12.5, "gdd_min": 2200, "gdd_max": 2600},
}

def get_crop_model(name):
    for k, m in MODELS.items():
        if k in str(name):
            return k, m
    return None, None

@st.cache_data(ttl=86400)
def discover_moag_layer_url():
    search_url = "https://www.arcgis.com/sharing/rest/search"
    queries = [
        'title:"שכבת החלקות החקלאיות" AND type:"Feature Service"',
        'title:"חלקות חקלאיות" AND owner:moag AND type:"Feature Service"',
        'tags:"חלקות חקלאיות" AND type:"Feature Service"'
    ]
    for q in queries:
        try:
            r = requests.get(search_url, params={"q": q, "f": "json", "num": 5}, timeout=10).json()
            for item in r.get("results", []):
                svc_url = item.get("url")
                if svc_url and ("FeatureServer" in svc_url or "MapServer" in svc_url):
                    base = svc_url.rstrip("/")
                    if not base[-1].isdigit():
                        base = f"{base}/0"
                    return f"{base}/query"
        except Exception:
            continue
    return ""

@st.cache_data(ttl=3600)
def fetch_moag_parcels(moag_query_url, crop, district, min_dunam=5, limit=60):
    if not moag_query_url or not moag_query_url.startswith("http"):
        return [], "לא הוגדרה כתובת שכבת חלקות תקינה של משרד החקלאות."

    wh = ["CoverType = 'שטח פתוח'", f"Dunam >= {min_dunam}"]
    if crop != "הכל":
        wh.append(f"GrowthName LIKE '%{crop}%'")
    if district != "הכל":
        wh.append(f"GeoDistrictName LIKE '%{district}%'")

    p = {
        "where": " AND ".join(wh),
        "outFields": "*",
        "returnGeometry": "true",
        "outSR": "4326",
        "resultRecordCount": limit,
        "f": "geojson"
    }
    try:
        r = requests.get(moag_query_url.strip(), params=p, timeout=25)
        if r.status_code != 200:
            return [], f"שגיאת שרת משרד החקלאות (קוד {r.status_code})."
        try:
            data = r.json()
        except ValueError:
            return [], "הקישור החזיר דף אינטרנט במקום נתוני מפה (JSON)."
        if "error" in data:
            return [], f"שגיאת שאילתה מהשרת: {data['error'].get('message', 'לא ידוע')}"
        return data.get("features", []), None
    except Exception as e:
        return [], f"תקלת תקשורת: {e}"

def extract_polygon_coords(geom):
    if not geom:
        return [], None, None
    t, c = geom.get("type"), geom.get("coordinates", [])
    rings, lons, lats = [], [], []
    polys = c if t == "Polygon" else (p[0] for p in c if p) if t == "MultiPolygon" else []
    for ring in polys:
        rings.append([(pt[1], pt[0]) for pt in ring])
        for pt in ring:
            lons.append(pt[0])
            lats.append(pt[1])
    if not lons:
        return [], None, None
    return rings, [min(lons), min(lats), max(lons), max(lats)], (sum(lats)/len(lats), sum(lons)/len(lons))

def run_scientific_analysis(bbox, centroid, growth_name, up_date_ms, client_id, client_secret):
    if not client_id or not client_secret:
        return {"ok": False, "error": "חסרים מפתחות גישה ללוויין Sentinel-2 (הזן אותם בהגדרות Secrets או בתיבת ההגדרות)."}

    model_key, model = get_crop_model(growth_name)
    if not model:
        return {"ok": False, "error": f"אין מודל אגרונומי מתוקף עבור '{growth_name}' – המערכת נמנעת מניחוש."}

    try:
        auth_r = requests.post(AUTH_URL, data={
            "grant_type": "client_credentials",
            "client_id": client_id.strip(),
            "client_secret": client_secret.strip()
        }, timeout=15)
        if auth_r.status_code != 200:
            return {"ok": False, "error": f"כשל באימות מול שרת הלוויין Copernicus (קוד {auth_r.status_code}). בדוק שהמפתחות תקינים."}
        token = auth_r.json().get("access_token")
    except Exception as e:
        return {"ok": False, "error": f"תקלת רשת מול שרת הלוויין: {e}"}

    now_utc = datetime.now(timezone.utc)
    start_120d = now_utc - timedelta(days=120)

    evalscript = """
    //VERSION=3
    function setup() {
      return {
        input: ["B04", "B08", "B11", "SCL", "dataMask"],
        output: [{ id: "ndvi", bands: 1 }, { id: "ndmi", bands: 1 }, { id: "dataMask", bands: 1 }]
      };
    }
    function evaluatePixel(s) {
      let isCloudOrShadow = (s.SCL == 3 || s.SCL == 8 || s.SCL == 9 || s.SCL == 10 || s.SCL == 11);
      let valid = (s.dataMask == 1 && !isCloudOrShadow) ? 1 : 0;
      let ndvi = (s.B08 - s.B04) / (s.B08 + s.B04 + 0.0001);
      let ndmi = (s.B08 - s.B11) / (s.B08 + s.B11 + 0.0001);
      return { ndvi: [ndvi], ndmi: [ndmi], dataMask: [valid] };
    }
    """

    payload = {
        "input": {"bounds": {"bbox": bbox}, "data": [{"type": "sentinel-2-l2a", "dataFilter": {"maxCloudCoverage": 60}}]},
        "aggregation": {
            "timeRange": {"from": start_120d.strftime("%Y-%m-%dT00:00:00Z"), "to": now_utc.strftime("%Y-%m-%dT23:59:59Z")},
            "aggregationInterval": {"of": "P10D"},
            "evalscript": evalscript
        }
    }

    clean_series = []
    try:
        s_r = requests.post(STATS_URL, headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"}, json=payload, timeout=25)
        if s_r.status_code != 200:
            return {"ok": False, "error": f"שגיאה בקבלת נתוני לוויין (קוד {s_r.status_code})."}

        for item in s_r.json().get("data", []):
            dt_from = item.get("interval", {}).get("from", "")[:10]
            ndvi_stats = item.get("outputs", {}).get("ndvi", {}).get("bands", {}).get("B0", {}).get("stats", {})
            ndmi_stats = item.get("outputs", {}).get("ndmi", {}).get("bands", {}).get("B0", {}).get("stats", {})
            sample_cnt = ndvi_stats.get("sampleCount", 0)
            nodata_cnt = ndvi_stats.get("noDataCount", 0)
            valid_ratio = (sample_cnt - nodata_cnt) / sample_cnt if sample_cnt > 0 else 0

            if valid_ratio >= 0.70 and ndvi_stats.get("mean") is not None:
                clean_series.append({
                    "date": dt_from,
                    "ndvi": round(ndvi_stats["mean"], 3),
                    "ndmi": round(ndmi_stats.get("mean", 0), 3)
                })
    except Exception as e:
        return {"ok": False, "error": f"תקלת תקשורת בניתוח לוויין: {e}"}

    if len(clean_series) < 3:
        return {"ok": False, "error": "אין מספיק מעברי לוויין נקיים מעננים ב-120 הימים האחרונים לחיזוי אמין."}

    planting_date_str = None
    for i in range(len(clean_series) - 1):
        if clean_series[i]["ndvi"] <= 0.25 and clean_series[i + 1]["ndvi"] > 0.25:
            planting_date_str = clean_series[i + 1]["date"]

    if not planting_date_str:
        planting_date_str = clean_series[0]["date"]
        biofix_note = "מחזור הגידול החל לפני תחילת חלון המדידה (מעל 120 יום)"
        confidence = 55
    else:
        biofix_note = f"זוהתה קפיצת צימוח (תחילת מחזור) סביב {planting_date_str}"
        confidence = 82

    if up_date_ms:
        try:
            up_dt = datetime.fromtimestamp(up_date_ms / 1000, tz=timezone.utc)
            if (now_utc - up_dt).days > 365:
                confidence -= 15
        except Exception:
            pass

    lat, lon = centroid
    w_end = (now_utc - timedelta(days=2)).strftime("%Y-%m-%d")
    if planting_date_str >= w_end:
        planting_date_str = (now_utc - timedelta(days=15)).strftime("%Y-%m-%d")

    w_url = f"{WEATHER_URL}?latitude={lat:.4f}&longitude={lon:.4f}&start_date={planting_date_str}&end_date={w_end}&daily=temperature_2m_max,temperature_2m_min&timezone=Asia%2FJerusalem"
    accumulated_gdd = 0
    days_counted = 0
    try:
        w_resp = requests.get(w_url, timeout=15).json()
        if "daily" not in w_resp:
            return {"ok": False, "error": "נתוני תחנת מזג האוויר אינם זמינים כרגע."}
        for tmax, tmin in zip(w_resp["daily"]["temperature_2m_max"], w_resp["daily"]["temperature_2m_min"]):
            if tmax is not None and tmin is not None:
                days_counted += 1
                avg_t = (tmax + tmin) / 2
                if avg_t > model["base"]:
                    accumulated_gdd += (avg_t - model["base"])
    except Exception as e:
        return {"ok": False, "error": f"שגיאה במשיכת נתוני אקלים: {e}"}

    if days_counted == 0 or accumulated_gdd == 0:
        return {"ok": False, "error": "לא נצברו מספיק ימי מעלה תקינים לחישוב."}

    avg_daily_gdd = accumulated_gdd / days_counted
    days_to_start = round(max(0, model["gdd_min"] - accumulated_gdd) / avg_daily_gdd)
    days_to_end = round(max(0, model["gdd_max"] - accumulated_gdd) / avg_daily_gdd)

    win_start = (now_utc + timedelta(days=days_to_start)).strftime("%d/%m/%Y")
    win_end = (now_utc + timedelta(days=days_to_end)).strftime("%d/%m/%Y")

    ndvi_vals = [x["ndvi"] for x in clean_series]
    ndmi_vals = [x["ndmi"] for x in clean_series]
    peak_ndvi = max(ndvi_vals)
    curr_ndvi = ndvi_vals[-1]
    curr_ndmi = ndmi_vals[-1]

    gdd_ratio = accumulated_gdd / model["gdd_min"]
    ndvi_drop_pct = ((peak_ndvi - curr_ndvi) / peak_ndvi * 100) if peak_ndvi > 0 else 0
    
    if gdd_ratio >= 0.85 and peak_ndvi >= 0.55 and ndvi_drop_pct >= 10 and curr_ndmi < ndmi_vals[-2]:
        alert_status = "🟢 חלון קטיף פעיל / בשלות מתקדמת – מומלץ ליצור קשר מיידי עם החקלאי!"
        confidence = min(95, confidence + 8)
    elif gdd_ratio >= 0.70 and curr_ndvi >= 0.50:
        alert_status = "🟡 שיא צימוח והתקרבות להבשלה – מומלץ לתאם בדיקה מול החקלאי בעוד 7–10 ימים."
    else:
        alert_status = "🔵 בשלבי גידול מוקדמים / ביניים – טרם הגיע לחלון הצלה."

    return {
        "ok": True,
        "crop": model_key,
        "biofix_note": biofix_note,
        "gdd": round(accumulated_gdd),
        "gdd_target": f"{model['gdd_min']}–{model['gdd_max']}",
        "window": f"{win_start} – {win_end}",
        "confidence": max(30, min(95, confidence)),
        "alert": alert_status,
        "curr_ndvi": curr_ndvi,
        "peak_ndvi": peak_ndvi,
        "curr_ndmi": curr_ndmi,
        "series": pd.DataFrame(clean_series)
    }

# --- תפריט סינון ראשי מותאם למובייל ולמחשב ---
with st.expander("🔎 סינון חלקות משרד החקלאות (לחץ לפתיחה/סגירה)", expanded=True):
    col1, col2 = st.columns(2)
    with col1:
        crop_choice = st.selectbox("בחר גידול בשטח פתוח:", ("עגבניות", "תפוחי אדמה", "גזר", "אבטיח", "פלפל", "חציל", "כרוב", "אבוקדו", "הדרים", "הכל"))
        min_dunam = st.number_input("שטח מינימלי לחלקה (דונם):", min_value=1, max_value=500, value=5, step=5)
    with col2:
        district_choice = st.selectbox("בחר מרחב גיאוגרפי:", ("הכל", "נגב", "מרכז", "שפלה והר", "צפון"))
        max_parcels = st.slider("כמות חלקות מרבית לטעינה:", min_value=20, max_value=200, value=60, step=20)

    has_secrets = ("CLIENT_ID" in st.secrets and "CLIENT_SECRET" in st.secrets)
    default_moag = st.secrets.get("MOAG_URL", "") if "MOAG_URL" in st.secrets else discover_moag_layer_url()

    if has_secrets:
        client_id = st.secrets["CLIENT_ID"]
        client_secret = st.secrets["CLIENT_SECRET"]
        moag_url_input = default_moag
    else:
        st.caption("⚙️ הגדרות חיבור (למנהלי מערכת):")
        client_id = st.text_input("Sentinel Client ID", type="password")
        client_secret = st.text_input("Sentinel Client Secret", type="password")
        moag_url_input = st.text_input("קישור API לשכבת החלקות:", value=default_moag)

features, err_msg = fetch_moag_parcels(moag_url_input, crop_choice, district_choice, min_dunam, max_parcels)
if err_msg:
    st.error(err_msg)
    st.stop()

st.success(f"נטענו **{len(features)} חלקות רשמיות** בשטח פתוח ממאגר משרד החקלאות.")

parcel_records = []
for f in features:
    props = f.get("properties", {})
    rings, bbox, centroid = extract_polygon_coords(f.get("geometry"))
    if not rings or not centroid:
        continue
    up_ms = props.get("Up_Date")
    up_str = datetime.fromtimestamp(up_ms / 1000, tz=timezone.utc).strftime("%d/%m/%Y") if up_ms else "לא ידוע"
    parcel_id = props.get("ID") or props.get("OBJECTID") or props.get("FID") or "לא צוין"
    parcel_records.append({
        "מספר חלקה": str(parcel_id),
        "יישוב": props.get("YeshuvName", ""),
        "מועצה": props.get("Moatza", ""),
        "מרחב": props.get("GeoDistrictName", ""),
        "גידול רשום": props.get("GrowthName", ""),
        "שטח (דונם)": round(float(props.get("Dunam", 0)), 1),
        "עדכון משרד החקלאות": up_str,
        "up_ms": up_ms,
        "rings": rings,
        "bbox": bbox,
        "centroid": centroid
    })

if not parcel_records:
    st.warning("לא נמצאו חלקות בשטח פתוח התואמות לסינון שבחרת.")
    st.stop()

df_display = pd.DataFrame(parcel_records)
tab1, tab2 = st.tabs(("🗺️ מפת חלקות ורשימה", "🛰️ ניתוח עומק לחלקה"))

with tab1:
    center_lat = sum(r["centroid"][0] for r in parcel_records) / len(parcel_records)
    center_lon = sum(r["centroid"][1] for r in parcel_records) / len(parcel_records)
    m = folium.Map(location=(center_lat, center_lon), zoom_start=9, tiles=SATELLITE_TILES, attr="Esri Satellite")
    
    all_lats = [r["centroid"][0] for r in parcel_records]
    all_lons = [r["centroid"][1] for r in parcel_records]
    m.fit_bounds([[min(all_lats), min(all_lons)], [max(all_lats), max(all_lons)]])

    for r in parcel_records:
        popup_html = (
            f"<div dir='rtl' style='font-family: Arial; width: 200px;'>"
            f"<b>חלקה מספר: {r['מספר חלקה']}</b><br>"
            f"<b>יישוב:</b> {r['יישוב']} ({r['מועצה']})<br>"
            f"<b>גידול רשום:</b> {r['גידול רשום']}<br>"
            f"<b>שטח:</b> {r['שטח (דונם)']} דונם<br>"
            f"<b>עדכון:</b> {r['עדכון משרד החקלאות']}"
            f"</div>"
        )
        folium.Polygon(
            locations=r["rings"],
            color="#FFD700",
            weight=2.5,
            fill=True,
            fill_opacity=0.25,
            popup=folium.Popup(popup_html, max_width=240),
            tooltip=f"חלקה {r['מספר חלקה']} | {r['גידול רשום']} ({r['יישוב']})"
        ).add_to(m)

    st_folium(m, use_container_width=True, height=400, returned_objects=[])
    export_df = df_display.drop(columns=["up_ms", "rings", "bbox", "centroid"])
    st.dataframe(export_df, use_container_width=True)
    csv_bytes = export_df.to_csv(index=False).encode("utf-8-sig")
    st.download_button(
        label="📥 הורד רשימה לאקסל (CSV)",
        data=csv_bytes,
        file_name=f"moag_parcels_{crop_choice}.csv",
        mime="text/csv"
    )

with tab2:
    st.subheader("בדיקה מדעית של חלקה מהחלל")
    options_map = {f"חלקה {r['מספר חלקה']} – {r['גידול רשום']} ({r['יישוב']}, {r['שטח (דונם)']} דונם)": r for r in parcel_records}
    chosen_label = st.selectbox("בחר חלקה לניתוח:", list(options_map.keys()))
    selected_parcel = options_map[chosen_label]
    st.write(f"**נתוני משרד החקלאות:** עדכון אחרון ב-**{selected_parcel['עדכון משרד החקלאות']}**.")
    if st.button("🛰️ הפעל ניתוח לוויין ואקלים לחלקה זו", use_container_width=True):
        with st.spinner("מנקה עננים וצללים, מאתר תחילת מחזור ומחשב ימי מעלה..."):
            res = run_scientific_analysis(
                selected_parcel["bbox"],
                selected_parcel["centroid"],
                selected_parcel["גידול רשום"],
                selected_parcel["up_ms"],
                client_id,
                client_secret
            )
            if not res["ok"]:
                st.error(f"⛔ **החיזוי נעצר מטעמי אמינות:** {res['error']}")
            else:
                st.success(res["alert"])
                c1, c2 = st.columns(2)
                c1.metric("חלון קטיף משוער", res["window"])
                c2.metric("רמת ביטחון מודל", f"{res['confidence']}%")
                c3, c4 = st.columns(2)
                c3.metric("ימי מעלה (GDD)", f"{res['gdd']} / {res['gdd_target']}")
                c4.metric("NDVI נוכחי (שיא)", f"{res['curr_ndvi']} ({res['peak_ndvi']})")
                st.info(f"**ניתוח פנולוגי:** {res['biofix_note']} | **לחות צמח (NDMI):** {res['curr_ndmi']}")
                st.write("**מגמת מדדי לוויין ב-120 הימים האחרונים:**")
                st.line_chart(res["series"].set_index("date")[["ndvi", "ndmi"]])

