import io
import re
from datetime import datetime, timedelta
import pandas as pd
import requests
import streamlit as st
from PIL import Image

try:
    from google import genai
    HAS_GENAI = True
except ImportError:
    HAS_GENAI = False

st.set_page_config(page_title="My Pick Live", page_icon="⚽", layout="centered")

st.markdown("""
<style>
.block-container { padding-top: 1.2rem; padding-bottom: 3rem; max-width: 600px; }
.pick-card {
    border-radius: 12px;
    padding: 12px 14px;
    margin-bottom: 10px;
    border: 1px solid #2e3440;
    background-color: #161b22;
    color: #f0f6fc;
}
.card-hit { border-left: 6px solid #2ea043; background-color: #0d2114; }
.card-miss { border-left: 6px solid #f85149; background-color: #261212; }
.card-void { border-left: 6px solid #8b949e; background-color: #1c2128; }
.card-live { border-left: 6px solid #d29922; background-color: #241e0e; }
.card-pre { border-left: 6px solid #388bfd; }

.card-top { display: flex; justify-content: space-between; font-size: 0.78rem; color: #8b949e; margin-bottom: 5px; }
.badge { padding: 2px 8px; border-radius: 999px; font-weight: 700; font-size: 0.73rem; color: white; }
.bg-hit { background-color: #2ea043; }
.bg-miss { background-color: #f85149; }
.bg-void { background-color: #6e7681; }
.bg-live { background-color: #d29922; }
.bg-pre { background-color: #388bfd; }

.match-row { display: flex; justify-content: space-between; align-items: center; font-size: 1.0rem; font-weight: 700; margin: 5px 0; }
.score-box { font-size: 1.2rem; font-weight: 800; letter-spacing: 1px; color: #ffffff; padding: 0 8px; }
.pick-info { font-size: 0.83rem; color: #c9d1d9; margin-top: 5px; padding-top: 5px; border-top: 1px solid #30363d; display: flex; justify-content: space-between; }
</style>
""", unsafe_allow_html=True)

LEAGUE_ENDPOINTS = {
    "EPL": ("soccer", "eng.1"),
    "LALIGA": ("soccer", "esp.1"),
    "SERIEA": ("soccer", "ita.1"),
    "BUNDESLIGA": ("soccer", "ger.1"),
    "LIGUE1": ("soccer", "fra.1"),
    "EREDIVISIE": ("soccer", "ned.1"),
    "UCL": ("soccer", "uefa.champions"),
    "UEL": ("soccer", "uefa.europa"),
    "UECL": ("soccer", "uefa.europa.conf"),
    "KLEAGUE": ("soccer", "kor.1"),
    "NBA": ("basketball", "nba"),
    "MLB": ("baseball", "mlb"),
    "NHL": ("hockey", "nhl"),
}

def normalize_name(name: str) -> str:
    return re.sub(r"[^a-z0-9가-힣]", "", str(name).lower())

@st.cache_data(ttl=120)
def fetch_espn_scoreboard(league_code: str, date_str: str):
    if league_code not in LEAGUE_ENDPOINTS:
        return []
    sport, league = LEAGUE_ENDPOINTS[league_code]
    results = []
    try:
        base_dt = datetime.strptime(date_str, "%Y-%m-%d")
        dates_to_check = [(base_dt + timedelta(days=d)).strftime("%Y%m%d") for d in (0, -1)]
    except Exception:
        dates_to_check = [datetime.now().strftime("%Y%m%d")]

    for d_str in dates_to_check:
        url = f"https://site.api.espn.com/apis/site/v2/sports/{sport}/{league}/scoreboard?dates={d_str}"
        try:
            res = requests.get(url, timeout=2)
            if res.status_code != 200:
                continue
            data = res.json()
            for ev in data.get("events", []):
                comp = ev.get("competitions", [{}])[0]
                competitors = comp.get("competitors", [])
                if len(competitors) < 2:
                    continue
                home = next((c for c in competitors if c.get("homeAway") == "home"), competitors[0])
                away = next((c for c in competitors if c.get("homeAway") == "away"), competitors[1])
                status_obj = ev.get("status", {}).get("type", {})
                results.append({
                    "home_names": [
                        home.get("team", {}).get("displayName", ""),
                        home.get("team", {}).get("shortDisplayName", ""),
                        home.get("team", {}).get("abbreviation", ""),
                    ],
                    "away_names": [
                        away.get("team", {}).get("displayName", ""),
                        away.get("team", {}).get("shortDisplayName", ""),
                        away.get("team", {}).get("abbreviation", ""),
                    ],
                    "home_score": int(home.get("score", 0)) if str(home.get("score", "")).isdigit() else 0,
                    "away_score": int(away.get("score", 0)) if str(away.get("score", "")).isdigit() else 0,
                    "state": status_obj.get("state", "pre"),
                    "detail": status_obj.get("shortDetail", ""),
                })
        except Exception:
            continue
    return results

def match_game(row, events):
    h_key = normalize_name(row.get("영문홈팀") or row.get("홈팀"))
    a_key = normalize_name(row.get("영문원정팀") or row.get("원정팀"))
    for ev in events:
        ev_h = [normalize_name(n) for n in ev["home_names"]]
        ev_a = [normalize_name(n) for n in ev["away_names"]]
        h_ok = any(h_key in n or n in h_key for n in ev_h if n)
        a_ok = any(a_key in n or n in a_key for n in ev_a if n)
        if h_ok and a_ok:
            return ev
    return None

def evaluate_pick(pick_type: str, selection: str, line: float, h_score: int, a_score: int, state: str):
    if state == "pre":
        return "예정"
    if state == "in":
        return "진행중"
    if state == "canceled":
        return "적특"

    pt = str(pick_type).strip()
    sel = str(selection).strip()

    if "승무패" in pt or "일반" in pt:
        actual = "홈승" if h_score > a_score else ("원정승" if h_score < a_score else "무")
        return "적중" if sel == actual else "비적중"
    elif "핸디" in pt:
        adj_home = h_score + float(line)
        if adj_home == a_score:
            return "적특"
        actual = "홈승" if adj_home > a_score else "원정승"
        return "적중" if sel == actual else "비적중"
    elif "언오버" in pt or "언더오버" in pt:
        total = h_score + a_score
        if total == float(line):
            return "적특"
        actual = "오버" if total > float(line) else "언더"
        return "적중" if sel == actual else "비적중"
    return "확인필요"

def parse_text_picks(raw_text: str):
    rows = []
    for line in raw_text.strip().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or line.startswith("날짜") or line.startswith("```"):
            continue
        parts = [p.strip() for p in line.split("|")]
        if len(parts) < 8:
            continue
        try:
            line_val = float(parts[6]) if parts[6] not in ("", "-") else 0.0
        except ValueError:
            line_val = 0.0
        try:
            odds_val = float(parts[7]) if parts[7] not in ("", "-") else 1.0
        except ValueError:
            odds_val = 1.0
        rows.append({
            "날짜": parts[0],
            "리그": parts[1].upper(),
            "홈팀": parts[2],
            "원정팀": parts[3],
            "유형": parts[4],
            "선택": parts[5],
            "기준점": line_val,
            "배당": odds_val,
            "영문홈팀": parts[8] if len(parts) > 8 else parts[2],
            "영문원정팀": parts[9] if len(parts) > 9 else parts[3],
            "홈점수": 0,
            "원정점수": 0,
            "상태": "pre",
            "상세": "경기 예정",
            "결과": "예정",
        })
    return pd.DataFrame(rows)

def extract_picks_from_image(image_file, api_key: str):
    client = genai.Client(api_key=api_key)
    img = Image.open(image_file)
    prompt = """
    이 프로토/스포츠토토 용지(또는 배팅 내역) 사진을 읽어서 각 경기를 아래 형식으로 한 줄씩 출력해 줘.
    다른 설명이나 인사말은 절대 쓰지 말고, 오직 데이터 줄만 출력해.
    형식: 날짜(YYYY-MM-DD) | 리그코드 | 홈팀(한글) | 원정팀(한글) | 유형 | 선택 | 기준점 | 배당 | 영문홈팀 | 영문원정팀

    규칙:
    - 리그코드는 EPL, LALIGA, SERIEA, BUNDESLIGA, LIGUE1, EREDIVISIE, UCL, UEL, UECL, KLEAGUE, NBA, MLB, NHL, KBO, KBL, WKBL, VLEAGUE 중 하나.
    - 유형은 승무패, 핸디캡, 언오버 중 하나. (용지에 H가 붙거나 +/- 숫자가 있으면 핸디캡, U/O는 언오버)
    - 선택은 승/패는 홈승/원정승/무, 언오버는 오버/언더로 변환.
    - 기준점은 핸디캡이나 언오버 숫자(예: -1.0, 1.0, 2.5), 일반 승무패는 0.
    - 영문홈팀과 영문원정팀은 ESPN에서 검색되는 표준 영문 팀명으로 적어줘(예: D자그레 -> Dinamo Zagreb).
    """
    response = client.models.generate_content(model="gemini-3.5-flash-lite", contents=[prompt, img])
    return response.text

if "slips" not in st.session_state:
    st.session_state.slips = []

st.title("⚽ My Pick Live")

with st.expander("➕ 새 조합 추가하기 (사진 / 텍스트 / 엑셀)", expanded=len(st.session_state.slips) == 0):
    c_name, c_bet = st.columns([2, 1])
    default_name = f"조합 #{len(st.session_state.slips) + 1}"
    slip_name = c_name.text_input("조합 이름", value=default_name)
    bet_amount = c_bet.number_input("배팅금(원)", min_value=0, value=10000, step=5000)

    tab1, tab2, tab3 = st.tabs(["📸 사진 올리기", "📋 텍스트 붙여넣기", "📊 엑셀 업로드"])

    with tab1:
        api_key = st.secrets.get("GEMINI_API_KEY", "")
        if not api_key:
            st.warning("사진 인식을 쓰려면 Streamlit 설정(Secrets)에 GEMINI_API_KEY를 등록해 주세요.")
        img_file = st.file_uploader("프로토 용지 또는 배팅 캡처 선택", type=["jpg", "jpeg", "png"])
        if img_file is not None and st.button("🔍 사진 읽어서 조합 추가", use_container_width=True, type="primary"):
            if not HAS_GEN
