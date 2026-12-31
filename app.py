import streamlit as st
import pandas as pd
import requests
import folium
from streamlit_folium import st_folium
from datetime import datetime, timezone, timedelta

st.set_page_config(page_title="חיזוי קטיף - הצלת מזון", layout="wide")
st.markdown("<style>.main, .stApp, div[data-testid='stSidebar'] { direction: rtl; text-align: right; }</style>", unsafe_allow_html=True)
st.title("🚜 חיזוי חלונות קטיף (משרד החקלאות + Sentinel-2)")

P = "https:" + "//"
MOAG_URL = P + "https://arcgis.com"
AUTH_URL = P + "identity.dataspace.copernicus.eu/auth/realms/CDSE/protocol/openid-connect/token"
STATS_URL = P + "sh.dataspace.copernicus.eu/api/v1/statistics"
WEATHER_URL = P + "https://open-meteo.com"
SATELLITE_TILES = TILES_URL = P + "https://arcgisonline.com{z}/{y}/{x}"

MODELS = {
    "עגבניות": {"base": 10.0, "min": 1250, "max": 1450},
    "תפוחי אדמה": {"base": 7.0, "min": 1400, "max": 1650},
    "גזר": {"base": 5.0, "min": 1100, "max": 1350},
    "אבטיח": {"base": 12.0, "min": 1100, "max": 1300},
    "פלפל": {"base": 10.0, "min": 1300, "max": 1550},
    "חציל": {"base": 11.0, "min": 1350, "max": 1600},
    "כרוב": {"base": 5.0, "min": 1050, "max": 1250},
    "אבוקדו": {"base": 12.0, "min": 2100, "max": 2500},
    "הדרים": {"base": 12.5, "min": 2200, "max": 2600},
}

def get_model(name):
    for k, m in MODELS.items():
        if k in str(name):
            return k, m
    return None, None

@st.cache_data(ttl=3600)
def fetch_parcels(crop, district, limit=60):
    wh = ["CoverType = 'שטח פתוח'", "Dunam >= 5"]
    if crop != "הכל":
        wh.append(f"GrowthName LIKE '%{crop}%'")
    if district != "הכל":
        wh.append(f"GeoDistrictName LIKE '%{district}%'")
    p = {"where": " AND ".join(wh), "outFields": "ID,YeshuvName,Moatza,GeoDistrictName,GrowthName,Dunam,Up_Date", "returnGeometry": "true", "outSR": "4326", "resultRecordCount": limit, "orderByFields": "Up_Date DESC", "f": "geojson"}
    try:
        r = requests.get(MOAG_URL, params=p, timeout=25)
        return (r.json().get("features", list()), None) if r.status_code == 200 else (list(), f"שגיאת שרת {r.status_code}")
    except Exception as e:
        return list(), f"תקלת תקשורת: {e}"

def parse_geom(geom):
    if not geom:
        return list(), None, None
    t, c = geom.get("type"), geom.get("coordinates", list())
    rings, lons, lats = list(), list(), list()
    polys = c if t == "Polygon" else (p[0] for p in c if p) if t == "MultiPolygon" else list()
    for ring in polys:
        rings.append(list((pt[1], pt[0]) for pt in ring))
        for pt in ring:
            lons.append(pt[0])
            lats.append(pt[1])
    if not lons:
        return list(), None, None
    return rings, list((min(lons), min(lats), max(lons), max(lats))), (sum(lats)/len(lats), sum(lons)/len(lons))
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

client_id = st.secrets.get("CLIENT_ID", "") if "CLIENT_ID" in st.secrets else st.sidebar.text_input("Sentinel Client ID", type="password")
client_secret = st.secrets.get("CLIENT_SECRET", "") if "CLIENT_SECRET" in st.secrets else st.sidebar.text_input("Sentinel Client Secret", type="password")

st.sidebar.header("🔎 סינון חלקות משרד החקלאות")
crop_choice = st.sidebar.selectbox("בחר גידול בשטח פתוח:", ("עגבניות", "תפוחי אדמה", "גזר", "אבטיח", "פלפל", "חציל", "כרוב", "אבוקדו", "הדרים", "הכל"))
district_choice = st.sidebar.selectbox("בחר מרחב גיאוגרפי:", ("הכל", "נגב", "מרכז", "שפלה והר", "צפון"))
max_parcels = st.sidebar.slider("כמות חלקות מרבית לטעינה:", min_value=20, max_value=200, value=60, step=20)

features, err_msg = fetch_moag_parcels(crop_choice, district_choice, max_parcels)

if err_msg:
    st.error(err_msg)
    st.stop()

st.success(f"נטענו בהצלחה **{len(features)} חלקות רשמיות** בשטח פתוח ממאגר משרד החקלאות.")

parcel_records = list()
for f in features:
    props = f.get("properties", dict())
    rings, bbox, centroid = extract_polygon_coords(f.get("geometry"))
    if not rings or not centroid:
        continue
    up_ms = props.get("Up_Date")
    up_str = datetime.fromtimestamp(up_ms / 1000, tz=timezone.utc).strftime("%d/%m/%Y") if up_ms else "לא ידוע"
    parcel_records.append({
        "מספר חלקה": str(props.get("ID", "")),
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
tab1, tab2 = st.tabs(("🗺️ מפת חלקות רשמיות וייצוא לאקסל", "🛰️ ניתוח עומק לחלקה נבחרת"))

with tab1:
    center_lat = sum(r["centroid"][0] for r in parcel_records) / len(parcel_records)
    center_lon = sum(r["centroid"][1] for r in parcel_records) / len(parcel_records)
    m = folium.Map(location=(center_lat, center_lon), zoom_start=9, tiles=SATELLITE_TILES, attr="Esri Satellite")

    for r in parcel_records:
        popup_html = (
            f"<div dir='rtl' style='font-family: Arial; width: 220px;'>"
            f"<b>חלקה מספר: {r['מספר חלקה']}</b><br>"
            f"<b>יישוב:</b> {r['יישוב']} ({r['מועצה']})<br>"
            f"<b>גידול רשום:</b> {r['גידול רשום']}<br>"
            f"<b>שטח:</b> {r['שטח (דונם)']} דונם<br>"
            f"<b>עדכון משרד החקלאות:</b> {r['עדכון משרד החקלאות']}"
            f"</div>"
        )
        folium.Polygon(
            locations=r["rings"],
            color="#FFD700",
            weight=2.5,
            fill=True,
            fill_opacity=0.25,
            popup=folium.Popup(popup_html, max_width=260),
            tooltip=f"חלקה {r['מספר חלקה']} | {r['גידול רשום']} ({r['יישוב']})"
        ).add_to(m)

    st_folium(m, width=1100, height=450, returned_objects=list())
    export_df = df_display.drop(columns=list(("up_ms", "rings", "bbox", "centroid")))
    st.dataframe(export_df, use_container_width=True)

    csv_bytes = export_df.to_csv(index=False).encode("utf-8-sig")
    st.download_button(
        label="📥 הורד רשימת חלקות רשמיות לאקסל (CSV)",
        data=csv_bytes,
        file_name=f"moag_parcels_{crop_choice}.csv",
        mime="text/csv"
    )

with tab2:
    st.subheader("בדיקה מדעית של חלקה מתוך הרשימה (ללא נתוני ברירת מחדל)")
    options_map = {f"חלקה {r['מספר חלקה']} – {r['גידול רשום']} ({r['יישוב']}, {r['שטח (דונם)']} דונם)": r for r in parcel_records}
    chosen_label = st.selectbox("בחר חלקה לניתוח מהחלל:", list(options_map.keys()))
    selected_parcel = options_map[chosen_label]

    st.write(f"**נתוני רישום משרד החקלאות:** תאריך עדכון אחרון של החלקה במאגר הממשלתי הוא **{selected_parcel['עדכון משרד החקלאות']}**.")

    if st.button("🛰️ הפעל ניתוח לוויין (SCL) ואקלים לחלקה זו"):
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
                c1, c2, c3, c4 = st.columns(4)
                c1.metric("חלון קטיף משוער", res["window"])
                c2.metric("רמת ביטחון מודל", f"{res['confidence']}%")
                c3.metric("ימי מעלה שנצברו (GDD)", f"{res['gdd']} / {res['gdd_target']}")
                c4.metric("NDVI נוכחי (שיא)", f"{res['curr_ndvi']} ({res['peak_ndvi']})")

                st.info(f"**ניתוח פנולוגי:** {res['biofix_note']} | **מדד לחות צמח (NDMI):** {res['curr_ndmi']}")
                st.write("**מגמת מדדי לוויין נקיים מעננים ב-120 הימים האחרונים:**")
                st.line_chart(res["series"].set_index("date")[list(("ndvi", "ndmi"))])

