import streamlit as st
import requests
import folium
from streamlit_folium import st_folium
import os
from dotenv import load_dotenv

from backend.models import SignalType, UrgencyLevel

# Load environmental variables
load_dotenv()

BACKEND_URL = os.getenv("BACKEND_URL", "http://localhost:8000")
REGION_ID = os.getenv("REGION_ID")
REGION_WRITE_TOKEN = os.getenv("REGION_WRITE_TOKEN")

SIGNAL_TYPES = [t.value for t in SignalType]
URGENCY_LEVELS = [u.value for u in UrgencyLevel]
URGENCY_MARKER_COLORS = {
    "critical": "red",
    "high": "orange",
    "normal": "blue",
    "info": "lightgray",
}

# Setup page config
st.set_page_config(
    page_title="Audio Memory Map",
    page_icon="🗺️",
    layout="wide",
    initial_sidebar_state="expanded"
)

# Custom premium styling using CSS
st.markdown("""
    <style>
        @import url('https://fonts.googleapis.com/css2?family=Outfit:wght@300;400;600;800&display=swap');

        /* Apply Outfit Font globally */
        html, body, [class*="css"] {
            font-family: 'Outfit', sans-serif;
        }

        /* Glassmorphic Cards & UI styling */
        .header-container {
            background: linear-gradient(135deg, #1e1e38 0%, #0d0d1b 100%);
            padding: 2.5rem;
            border-radius: 20px;
            color: white;
            text-align: center;
            margin-bottom: 2rem;
            box-shadow: 0 8px 32px 0 rgba(0, 0, 0, 0.37);
            border: 1px solid rgba(255, 255, 255, 0.08);
        }

        .header-title {
            font-size: 2.8rem;
            font-weight: 800;
            background: linear-gradient(90deg, #ff7b00, #ffae00);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
            margin-bottom: 0.5rem;
        }

        .header-subtitle {
            font-size: 1.1rem;
            font-weight: 300;
            color: #d1d1e0;
        }

        /* Customize sidebar */
        .css-1d391tw {
            background-color: #0d0d1b !important;
        }

        /* Custom buttons styling */
        div.stButton > button:first-child {
            background: linear-gradient(90deg, #ff7b00, #ffae00);
            color: white;
            border: none;
            border-radius: 10px;
            padding: 0.6rem 2rem;
            font-weight: 600;
            box-shadow: 0 4px 15px rgba(255, 123, 0, 0.3);
            transition: all 0.3s ease;
        }

        div.stButton > button:first-child:hover {
            transform: translateY(-2px);
            box-shadow: 0 6px 20px rgba(255, 123, 0, 0.5);
            background: linear-gradient(90deg, #ffae00, #ff7b00);
        }
    </style>
""", unsafe_allow_html=True)

# App Header
st.markdown("""
    <div class="header-container">
        <div class="header-title">🗺️ Audio Memory Map</div>
        <div class="header-subtitle">Drop a voice signal onto the map — need, hazard, update, or resource.</div>
    </div>
""", unsafe_allow_html=True)

# Fetch signals from API helper
def fetch_signals():
    try:
        params = {"region_id": REGION_ID} if REGION_ID else {}
        response = requests.get(f"{BACKEND_URL}/signals", params=params)
        if response.status_code == 200:
            return response.json()
        else:
            st.error(f"Error fetching signals: {response.text}")
            return []
    except Exception as e:
        st.error(f"Failed to connect to backend API: {e}")
        return []

# Where the map opens and the pin starts: the middle of the region being
# reported on, since the API rejects reports from outside it.
def region_center():
    if not REGION_ID:
        return None
    try:
        response = requests.get(f"{BACKEND_URL}/regions/{REGION_ID}")
        if response.status_code == 200:
            region = response.json()
            return (
                (region["min_lat"] + region["max_lat"]) / 2,
                (region["min_lon"] + region["max_lon"]) / 2,
            )
    except Exception:
        pass  # fetch_signals reports a backend that can't be reached
    return None

# Upload signal to API helper
def upload_signal(title, lat, lon, signal_type, urgency, transcript, audio_file):
    files = {"audio": (audio_file.name, audio_file.read(), audio_file.type)}
    data = {
        "region_id": REGION_ID,
        "type": signal_type,
        "urgency": urgency,
        "lat": lat,
        "lon": lon,
        "transcript": transcript,
    }
    if title:
        data["title"] = title
    headers = {"X-Region-Token": REGION_WRITE_TOKEN} if REGION_WRITE_TOKEN else {}
    try:
        response = requests.post(f"{BACKEND_URL}/signals", data=data, files=files, headers=headers)
        if response.status_code == 403:
            return False, (
                "REGION_ID and REGION_WRITE_TOKEN in your .env don't match a region on this backend. "
                "Run `make seed-region`, put the two values it prints in .env, then restart Streamlit."
            )
        return response.status_code in (200, 201), response.json()
    except Exception as e:
        return False, str(e)

DEFAULT_CENTER = (40.7128, -73.9352)

if "home" not in st.session_state:
    center = region_center()
    if center is not None:
        st.session_state.home = center
HOME = st.session_state.get("home", DEFAULT_CENTER)

if "pinned_lat" not in st.session_state:
    st.session_state.pinned_lat, st.session_state.pinned_lon = HOME
# Where the map is centered. Clicking the map must not move it, so this only
# changes when coordinates are typed, the pin is reset or a report is sent.
if "map_center" not in st.session_state:
    st.session_state.map_center = HOME
if "pin_mode" not in st.session_state:
    st.session_state.pin_mode = True
if "manual_coords" not in st.session_state:
    st.session_state.manual_coords = False

# Sidebar for Reporting Signals
st.sidebar.markdown("### 🎙️ Report Signal")

if not REGION_ID or not REGION_WRITE_TOKEN:
    st.sidebar.warning(
        "Not configured yet. Run `make seed-region`, then add the printed "
        "`region_id` and `write_token` to your `.env` as `REGION_ID` and "
        "`REGION_WRITE_TOKEN` (see README)."
    )

st.sidebar.markdown("#### 📍 Location")
st.session_state.pin_mode = st.sidebar.toggle(
    "Pin on map",
    value=st.session_state.pin_mode,
    help="When on, click anywhere on the map to set this signal's location.",
)
st.session_state.manual_coords = st.sidebar.toggle(
    "Enter coordinates manually",
    value=st.session_state.manual_coords,
    help="Show latitude and longitude fields instead of clicking the map.",
)

if st.session_state.manual_coords:
    st.session_state.pinned_lat = st.sidebar.number_input(
        "Latitude",
        format="%.6f",
        value=float(st.session_state.pinned_lat),
    )
    st.session_state.pinned_lon = st.sidebar.number_input(
        "Longitude",
        format="%.6f",
        value=float(st.session_state.pinned_lon),
    )
    st.session_state.map_center = (st.session_state.pinned_lat, st.session_state.pinned_lon)
else:
    if st.session_state.pin_mode:
        st.sidebar.info("Click the map to drop a pin for this signal.")
    else:
        st.sidebar.caption("Turn on **Pin on map** to choose a location by clicking.")
    st.sidebar.markdown(
        f"**Pinned location:** {st.session_state.pinned_lat:.5f}, {st.session_state.pinned_lon:.5f}"
    )
    if st.sidebar.button("Reset pin", use_container_width=True):
        st.session_state.pinned_lat, st.session_state.pinned_lon = HOME
        st.session_state.map_center = HOME
        st.rerun()

with st.sidebar.form("signal_form", clear_on_submit=True):
    signal_type = st.selectbox("Type", SIGNAL_TYPES, index=SIGNAL_TYPES.index("need"))
    urgency = st.selectbox("Urgency", URGENCY_LEVELS, index=URGENCY_LEVELS.index("normal"))
    title = st.text_input("Title (optional)", placeholder="E.g., Need water near the market")
    transcript = st.text_area("Transcript / Notes (Optional)", placeholder="What happened here?")
    audio_file = st.file_uploader("Upload Audio (WAV or MP3)", type=["wav", "mp3"])

    submitted = st.form_submit_button("Report Signal")

    if submitted:
        if not REGION_ID or not REGION_WRITE_TOKEN:
            st.sidebar.error("Set REGION_ID and REGION_WRITE_TOKEN in your .env first (see README).")
        elif not audio_file:
            st.sidebar.error("Please upload an audio file.")
        else:
            with st.spinner("Reporting signal..."):
                success, res = upload_signal(
                    title,
                    st.session_state.pinned_lat,
                    st.session_state.pinned_lon,
                    signal_type,
                    urgency,
                    transcript,
                    audio_file,
                )
                if success:
                    st.session_state.map_center = (st.session_state.pinned_lat, st.session_state.pinned_lon)
                    st.sidebar.success("Signal reported successfully!")
                    st.rerun()
                else:
                    st.sidebar.error(f"Failed to report signal: {res}")

# Main Layout
col_map, col_details = st.columns([2, 1])

signals = fetch_signals()

with col_map:
    st.subheader("Interactive Signal Map")
    if st.session_state.pin_mode and not st.session_state.manual_coords:
        st.caption("Click the map to pin where this signal happened.")

    m = folium.Map(location=st.session_state.map_center, zoom_start=12)

    # The pending pin goes in its own layer, so moving it doesn't redraw the map
    pending_pin = folium.FeatureGroup(name="New signal")
    folium.Marker(
        [st.session_state.pinned_lat, st.session_state.pinned_lon],
        tooltip="New signal location",
        icon=folium.Icon(color="red", icon="map-pin", prefix="fa"),
    ).add_to(pending_pin)

    # Add markers
    for signal in signals:
        audio_url = f"{BACKEND_URL}/signals/{signal['id']}/audio"
        transcript_text = signal.get("transcript_original") or ""
        popup_html = f"""
        <div style="font-family: 'Outfit', sans-serif; font-size: 13px; min-width: 200px;">
            <b>{signal['title']}</b><br>
            <span style="color: #666; font-size: 11px;">
                {signal['type']} · {signal['urgency']} · {signal['status']}
            </span><br>
            <span style="color: #666; font-size: 11px;">{signal['lat']:.4f}, {signal['lon']:.4f}</span><br>
            <hr style="margin: 5px 0;">
            {f'<p style="margin: 5px 0; font-style: italic;">"{transcript_text}"</p>' if transcript_text else ''}
            <audio controls style="width: 100%; height: 30px; margin-top: 5px;">
                <source src="{audio_url}" type="audio/wav">
                Your browser does not support the audio element.
            </audio>
        </div>
        """

        folium.Marker(
            [signal["lat"], signal["lon"]],
            popup=folium.Popup(popup_html, max_width=300),
            tooltip=f"{signal['title']} ({signal['urgency']})",
            icon=folium.Icon(
                color=URGENCY_MARKER_COLORS.get(signal["urgency"], "blue"),
                icon="volume-up",
                prefix="fa",
            ),
        ).add_to(m)

    # Render map and capture clicks when pin mode is active
    map_data = st_folium(
        m,
        width="100%",
        height=500,
        key="signal_map",
        center=st.session_state.map_center,
        feature_group_to_add=pending_pin,
        returned_objects=["last_clicked"],
    )

    if (
        st.session_state.pin_mode
        and not st.session_state.manual_coords
        and map_data
        and map_data.get("last_clicked")
    ):
        clicked = map_data["last_clicked"]
        if (
            abs(clicked["lat"] - st.session_state.pinned_lat) > 1e-6
            or abs(clicked["lng"] - st.session_state.pinned_lon) > 1e-6
        ):
            st.session_state.pinned_lat = clicked["lat"]
            st.session_state.pinned_lon = clicked["lng"]
            st.rerun()

with col_details:
    st.subheader("Reported Signals")
    if not signals:
        st.info("No signals reported yet. Use the sidebar to report your first one!")
    else:
        for signal in signals:
            audio_url = f"{BACKEND_URL}/signals/{signal['id']}/audio"
            with st.container(border=True):
                st.markdown(f"**{signal['title']}**")
                st.caption(f"{signal['type']} · {signal['urgency']} · {signal['status']}")
                st.caption(f"📍 {signal['lat']:.5f}, {signal['lon']:.5f}")
                if signal.get("transcript_original"):
                    st.write(signal["transcript_original"])
                # Audio player using URL stream
                st.audio(audio_url)
                st.divider()
