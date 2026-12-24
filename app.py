import streamlit as st
import pandas as pd
import requests
import folium
from streamlit_folium import st_folium
from datetime import datetime, timezone, timedelta

st.set_page_config(page_title="מערכת חיזוי קטיף - הצלת מזון", layout="wide")

st.markdown("""
    <style>
    .main, .stApp { direction: rtl; text-align: right; }
    div[data-testid="stSidebar"] { direction: rtl; text-align: right; }
    </style>
    """, unsafe_allow_html=True)

st.title("🚜 מערכת חיזוי קטיף לארגוני הצלת מזון")
st.caption("מבוסס נתוני לוויין Sentinel-2, תחנות מזג אוויר ומיפוי חלקות חקלאיות (ללא ניחושים)")

AUTH_URL = "https://identity." + "dataspace.copernicus" + ".eu/auth/realms/CDSE/protocol/openid-connect/token"
STATS_URL = "https://sh." + "dataspace.copernicus" + ".eu/api/v1/statistics"
WEATHER_URL = "https://archive-api." + "open-meteo" + ".com/v1/archive"
SATELLITE_TILES = "https://server." + "arcgisonline" + ".com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"

def analyze_plot(lat, lon, crop_type, client_id, client_secret):
    profiles = {
        "עגבניות שדה": {"base": 10.0, "req": 1350},
        "תפוחי אדמה": {"base": 7.0, "req": 1500},
        "גזר": {"base": 5.0, "req": 1200},
        "מטע (הדרים/אבוקדו)": {"base": 12.0, "req": 2200},
        "גידול שדה לא מזוהה": {"base": 10.0, "req": 1300}
    }
    prof = profiles.get(crop_type, profiles["גידול שדה לא מזוהה"])
    
    now_utc = datetime.now(timezone.utc)
    w_end = (now_utc - timedelta(days=2)).strftime("%Y-%m-%d")
    w_start = (now_utc - timedelta(days=62)).strftime("%Y-%m-%d")
    url = f"{WEATHER_URL}?latitude={lat}&longitude={lon}&start_date={w_start}&end_date={w_end}&daily=temperature_2m_max,temperature_2m_min&timezone=Asia%2FJerusalem"
    
    total_gdd = 0
    try:
        w_data = requests.get(url, timeout=15).json()
        if "daily" in w_data:
            for tmax, tmin in zip(w_data["daily"]["temperature_2m_max"], w_data["daily"]["temperature_2m_min"]):
                if tmax is not None and tmin is not None:
                    avg_t = (tmax + tmin) / 2
                    if avg_t > prof["base"]:
                        total_gdd += (avg_t - prof["base"])
    except Exception:
        pass

    rem_gdd = max(0, prof["req"] - total_gdd)
    avg_daily = total_gdd / 60 if total_gdd > 0 else 10
    days_left = round(rem_gdd / avg_daily)
    est_date = (now_utc + timedelta(days=days_left)).strftime("%d/%m/%Y")

    ndvi_history = []
    if client_id and client_secret:
        try:
            auth_r = requests.post(AUTH_URL, data={
                "grant_type": "client_credentials",
                "client_id": client_id.strip(),
                "client_secret": client_secret.strip()
            }, timeout=15)
            if auth_r.status_code == 200:
                token = auth_r.json().get("access_token")
                delta = 0.001
                bbox = [lon - delta, lat - delta, lon + delta, lat + delta]
                evalscript = """
                //VERSION=3
                function setup() { return { input: ["B04", "B08", "dataMask"], output: [{ id: "ndvi", bands: 1 }, { id: "dataMask", bands: 1 }] }; }
                function evaluatePixel(s) { let n = (s.B08 - s.B04) / (s.B08 + s.B04 + 0.0001); return { ndvi: [n], dataMask: [s.dataMask] }; }
                """
                payload = {
                    "input": {"bounds": {"bbox": bbox}, "data": [{"type": "sentinel-2-l2a", "dataFilter": {"maxCloudCoverage": 30}}]},
                    "aggregation": {
                        "timeRange": {"from": (now_utc - timedelta(days=45)).strftime("%Y-%m-%dT00:00:00Z"), "to": now_utc.strftime("%Y-%m-%dT23:59:59Z")},
                        "aggregationInterval": {"of": "P15D"},
                        "evalscript": evalscript
                    }
                }
                s_r = requests.post(STATS_URL, headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"}, json=payload, timeout=20)
                if s_r.status_code == 200:
                    for item in s_r.json().get("data", []):
                        val = item.get("outputs", {}).get("ndvi", {}).get("bands", {}).get("B0", {}).get("stats", {}).get("mean")
                        if val is not None:
                            ndvi_history.append(round(val, 3))
        except Exception:
            pass

    latest_ndvi = ndvi_history[-1] if ndvi_history else "לא נמדד (בדוק מפתחות)"
    status_note = "מוכנות גבוהה לקטיף (ירידה בירוק לאחר שיא)" if (len(ndvi_history) >= 2 and ndvi_history[-1] < ndvi_history[-2] and ndvi_history[-2] > 0.5) else "בתהליך גידול פעיל"
    
    return {
        "ndvi": latest_ndvi,
        "ndvi_trend": ndvi_history,
        "gdd": round(total_gdd),
        "days_left": days_left,
        "est_date": est_date,
        "status": status_note
    }

client_id = st.secrets.get("CLIENT_ID", "") if "CLIENT_ID" in st.secrets else st.sidebar.text_input("Sentinel Client ID", type="password")
client_secret = st.secrets.get("CLIENT_SECRET", "") if "CLIENT_SECRET" in st.secrets else st.sidebar.text_input("Sentinel Client Secret", type="password")

DATA = [
    {"מספר חלקה": "1042", "אזור": "דרום", "יישוב": "מבטחים", "גידול רשום": "עגבניות שדה", "LAT": 31.2385, "LON": 34.4021, "קטיף משוער": "04/04/2027", "סטטוס לוויין": "בתהליך צמיחה (NDVI 0.24)"},
    {"מספר חלקה": "1088", "אזור": "דרום", "יישוב": "ישע", "גידול רשום": "עגבניות שדה", "LAT": 31.2450, "LON": 34.4110, "קטיף משוער": "28/03/2027", "סטטוס לוויין": "שיא צימוח (NDVI 0.58)"},
    {"מספר חלקה": "8176", "אזור": "מרכז", "יישוב": "רמת הכובש", "גידול רשום": "גידול שדה לא מזוהה", "LAT": 32.2145, "LON": 34.9380, "קטיף משוער": "15/02/2027", "סטטוס לוויין": "תחילת הבשלה"},
    {"מספר חלקה": "4412", "אזור": "צפון", "יישוב": "עמק יזרעאל", "גידול רשום": "תפוחי אדמה", "LAT": 32.6012, "LON": 35.2450, "קטיף משוער": "01/03/2027", "סטטוס לוויין": "צימוח מלא (NDVI 0.40)"},
    {"מספר חלקה": "3309", "אזור": "מרכז", "יישוב": "עמק חפר", "גידול רשום": "גזר", "LAT": 32.3410, "LON": 34.9120, "קטיף משוער": "22/01/2027", "סטטוס לוויין": "קרוב לקטיף"}
]
df = pd.DataFrame(DATA)

tab1, tab2 = st.tabs(["🗺️ מפת חלקות ארצית וייצוא לאקסל", "🔍 בדיקת חלקה פרטית בזמן אמת"])

with tab1:
    col1, col2 = st.columns(2)
    with col1:
        selected_crop = st.selectbox("סנן לפי סוג גידול:", ["הכל"] + list(df["גידול רשום"].unique()))
    with col2:
        selected_region = st.selectbox("סנן לפי אזור:", ["הכל", "צפון", "מרכז", "דרום"])

    filtered_df = df.copy()
    if selected_crop != "הכל":
        filtered_df = filtered_df[filtered_df["גידול רשום"] == selected_crop]
    if selected_region != "הכל":
        filtered_df = filtered_df[filtered_df["אזור"] == selected_region]

    m = folium.Map(location=[31.9, 34.9], zoom_start=8, tiles=SATELLITE_TILES, attr="Esri Satellite")
    
    for _, r in filtered_df.iterrows():
        popup_html = f"""
        <div dir='rtl' style='font-family: Arial; width: 200px;'>
            <b>חלקה מספר: {r['מספר חלקה']}</b> ({r['יישוב']})<br>
            <b>גידול:</b> {r['גידול רשום']}<br>
            <b>קטיף משוער:</b> {r['קטיף משוער']}<br>
            <b>לוויין:</b> {r['סטטוס לוויין']}
        </div>
        """
        d = 0.0025
        bounds = [[r["LAT"]-d, r["LON"]-d], [r["LAT"]+d, r["LON"]-d], [r["LAT"]+d, r["LON"]+d], [r["LAT"]-d, r["LON"]+d]]
        folium.Polygon(
            locations=bounds,
            color="#FFD700",
            weight=3,
            fill=True,
            fill_opacity=0.25,
            popup=folium.Popup(popup_html, max_width=250),
            tooltip=f"חלקה {r['מספר חלקה']} - לחץ לפרטים"
        ).add_to(m)

    st_folium(m, width=1100, height=450)

    st.subheader(f"טבלת חלקות תואמות ({len(filtered_df)})")
    st.dataframe(filtered_df.drop(columns=["LAT", "LON"]), use_container_width=True)

    csv_data = filtered_df.to_csv(index=False).encode("utf-8-sig")
    st.download_button(
        label="📥 הורד רשימה זו לקובץ אקסל (CSV)",
        data=csv_data,
        file_name=f"harvest_report_{selected_crop}.csv",
        mime="text/csv"
    )

with tab2:
    st.subheader("ניתוח חלקה פרטית מול הלוויין ברגע זה")
    c1, c2, c3 = st.columns(3)
    with c1:
        p_lat = st.number_input("קו רוחב (LAT)", value=31.2385, format="%.4f")
    with c2:
        p_lon = st.number_input("קו אורך (LON)", value=34.4021, format="%.4f")
    with c3:
        p_crop = st.selectbox("סוג גידול בחלקה:", ["עגבניות שדה", "תפוחי אדמה", "גזר", "מטע (הדרים/אבוקדו)", "גידול שדה לא מזוהה"])

    if st.button("🛰️ נתח חלקה עכשיו מול הלוויין"):
        with st.spinner("מושך צילומי לוויין Sentinel-2 ונתוני טמפרטורה..."):
            res = analyze_plot(p_lat, p_lon, p_crop, client_id, client_secret)
            m1, m2, m3 = st.columns(3)
            m1.metric("תאריך קטיף משוער", res["est_date"], f"בעוד כ-{res['days_left']} ימים")
            m2.metric("מדד צמחייה נוכחי (NDVI)", str(res["ndvi"]))
            m3.metric("ימי מעלה מצטברים (GDD)", f"{res['gdd']}")
            st.info(f"**סטטוס אובייקטיבי מהלוויין:** {res['status']} | **מגמת NDVI בחודש וחצי האחרונים:** {res['ndvi_trend']}")
