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

FALLBACK_GROUPS = {
    "UCL": ["UEL", "UECL"],
    "UEL": ["UECL", "UCL"],
    "UECL": ["UEL", "UCL"],
    "EPL": ["UCL", "UEL", "UECL"],
    "LALIGA": ["UCL", "UEL", "UECL"],
    "SERIEA": ["UCL", "UEL", "UECL"],
    "BUNDESLIGA": ["UCL", "UEL", "UECL"],
    "LIGUE1": ["UCL", "UEL", "UECL"],
    "EREDIVISIE": ["UCL", "UEL", "UECL"],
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
        dates_to_check = [(base_dt + timedelta(days=d)).strftime("%Y%m%d") for d in (0, -1, 1)]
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

def find_game_with_fallback(row):
    primary = str(row["리그"]).upper()
    date_str = str(row["날짜"])
    candidates = [primary] + FALLBACK_GROUPS.get(primary, [])
    for lg in candidates:
        events = fetch_espn_scoreboard(lg, date_str)
        matched = match_game(row, events)
        if matched:
            return matched, lg
    return None, primary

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
    - 리그코드는 EPL, LALIGA, SERIEA, BUNDESLIGA, LIGUE1, EREDIVISIE, UCL, UEL, UECL, KLEAGUE, NBA, MLB, NHL, KBO, KBL, WKBL, VLEAGUE 중 하나. (목요일/금요일 새벽 유럽 대항전은 주로 UEL 또는 UECL)
    - 유형은 승무패, 핸디캡, 언오버 중 하나. (용지에 H가 붙거나 +/- 숫자가 있으면 핸디캡, U/O는 언오버)
    - 선택은 승/패는 홈승/원정승/무, 언오버는 오버/언더로 변환.
    - 기준점은 핸디캡이나 언오버 숫자(예: -1.0, 1.0, 2.5), 일반 승무패는 0.
    - 영문홈팀과 영문원정팀은 ESPN에서 검색되는 표준 영문 팀명으로 적어줘(예: D자그레 -> Dinamo Zagreb, 리가FC -> RFS 또는 Riga).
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
            if not HAS_GENAI:
                st.error("google-genai 패키지가 설치되지 않았습니다.")
            elif not api_key:
                st.error("GEMINI_API_KEY가 설정되지 않았습니다.")
            else:
                with st.spinner("사진에서 경기 정보를 읽는 중..."):
                    try:
                        extracted_text = extract_picks_from_image(img_file, api_key)
                        df_img = parse_text_picks(extracted_text)
                        if not df_img.empty:
                            st.session_state.slips.append({
                                "id": datetime.now().strftime("%H%M%S%f"),
                                "name": slip_name or default_name,
                                "bet": bet_amount,
                                "df": df_img,
                            })
                            st.rerun()
                        else:
                            st.error("경기를 인식하지 못했습니다. 사진이 선명한지 확인해 주세요.")
                            st.code(extracted_text)
                    except Exception as e:
                        st.error(f"인식 중 오류 발생: {e}")

    with tab2:
        raw_input = st.text_area(
            "제미나이 [복사용 픽]을 붙여넣으세요",
            height=130,
            placeholder="2026-12-11 | UEL | 리가FC | 아탈란타 | 핸디캡 | 원정승 | 1.0 | 2.23 | Riga | Atalanta",
        )
        if st.button("✅ 텍스트 조합 추가", use_container_width=True, type="primary"):
            df_new = parse_text_picks(raw_input)
            if not df_new.empty:
                st.session_state.slips.append({
                    "id": datetime.now().strftime("%H%M%S%f"),
                    "name": slip_name or default_name,
                    "bet": bet_amount,
                    "df": df_new,
                })
                st.rerun()
            else:
                st.warning("형식에 맞는 픽이 없습니다.")

    with tab3:
        uploaded = st.file_uploader("엑셀 파일 (.xlsx) 선택", type=["xlsx"])
        if uploaded is not None and st.button("📥 엑셀 조합 추가", use_container_width=True):
            df_xl = pd.read_excel(uploaded)
            for col, default in [("영문홈팀", ""), ("영문원정팀", ""), ("홈점수", 0), ("원정점수", 0), ("상태", "pre"), ("상세", "경기 예정"), ("결과", "예정")]:
                if col not in df_xl.columns:
                    df_xl[col] = default
            st.session_state.slips.append({
                "id": datetime.now().strftime("%H%M%S%f"),
                "name": slip_name or default_name,
                "bet": bet_amount,
                "df": df_xl,
            })
            st.rerun()

if st.session_state.slips:
    b1, b2, b3 = st.columns([1.2, 1.2, 0.8])
    with b1:
        if st.button("🔄 전체 스코어 갱신", use_container_width=True):
            fetch_espn_scoreboard.clear()
            st.rerun()
    with b2:
        all_dfs = []
        for s in st.session_state.slips:
            tmp = s["df"].copy()
            tmp.insert(0, "조합명", s["name"])
            all_dfs.append(tmp)
        merged_df = pd.concat(all_dfs, ignore_index=True)
        output = io.BytesIO()
        merged_df.to_excel(output, index=False, engine="openpyxl")
        st.download_button(
            label="💾 전체 엑셀 저장",
            data=output.getvalue(),
            file_name=f"all_picks_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
        )
    with b3:
        if st.button("🗑️ 전체삭제", use_container_width=True):
            st.session_state.slips = []
            st.rerun()

    with st.spinner("실시간 스코어 확인 중..."):
        for s_idx, slip in enumerate(st.session_state.slips):
            df = slip["df"].copy()
            for idx, row in df.iterrows():
                if row["상태"] == "manual_post":
                    continue
                matched, matched_lg = find_game_with_fallback(row)
                if matched:
                    df.at[idx, "리그"] = matched_lg
                    df.at[idx, "홈점수"] = matched["home_score"]
                    df.at[idx, "원정점수"] = matched["away_score"]
                    df.at[idx, "상태"] = matched["state"]
                    df.at[idx, "상세"] = matched["detail"]
                st_eval = "post" if df.at[idx, "상태"] in ("post", "manual_post") else df.at[idx, "상태"]
                df.at[idx, "결과"] = evaluate_pick(row["유형"], row["선택"], row["기준점"], df.at[idx, "홈점수"], df.at[idx, "원정점수"], st_eval)

            st.session_state.slips[s_idx]["df"] = df

            combo_odds = 1.0
            has_miss = (df["결과"] == "비적중").any()
            all_done = df["결과"].isin(["적중", "비적중", "적특"]).all()

            if has_miss:
                combo_odds = 0.0
                slip_status = "❌ 미적중"
            else:
                for _, r in df.iterrows():
                    if r["결과"] != "적특":
                        combo_odds *= float(r["배당"])
                slip_status = "✅ 올킬 적중!" if all_done else "⏳ 진행중"

            est_win = int(slip["bet"] * combo_odds)

            h_col1, h_col2 = st.columns([4, 1])
            with h_col1:
                st.markdown(f"### 📁 {slip['name']}  `{slip_status}`")
                st.caption(f"{len(df)}폴더 · 조합배당 **{combo_odds:.2f}배** · 예상당첨 **{est_win:,}원**")
            with h_col2:
                if st.button("삭제", key=f"del_{slip['id']}", use_container_width=True):
                    st.session_state.slips.pop(s_idx)
                    st.rerun()

            for idx, row in df.iterrows():
                res = row["결과"]
                c_cls, b_cls = {
                    "적중": ("card-hit", "bg-hit"),
                    "비적중": ("card-miss", "bg-miss"),
                    "적특": ("card-void", "bg-void"),
                    "진행중": ("card-live", "bg-live"),
                }.get(res, ("card-pre", "bg-pre"))

                line_txt = f" ({row['기준점']:+g})" if row["유형"] == "핸디캡" else (f" ({row['기준점']:g})" if "언" in str(row["유형"]) else "")
                score_txt = f"{int(row['홈점수'])} : {int(row['원정점수'])}" if res != "예정" else "VS"

                st.markdown(f"""
                <div class="pick-card {c_cls}">
                    <div class="card-top">
                        <span>{row['날짜']} · {row['리그']} · {row['상세']}</span>
                        <span class="badge {b_cls}">{res}</span>
                    </div>
                    <div class="match-row">
                        <span style="flex:1; text-align:left;">{row['홈팀']}</span>
                        <span class="score-box">{score_txt}</span>
                        <span style="flex:1; text-align:right;">{row['원정팀']}</span>
                    </div>
                    <div class="pick-info">
                        <span>픽: <b>{row['유형']} {row['선택']}{line_txt}</b></span>
                        <span>배당: <b>{float(row['배당']):.2f}</b></span>
                    </div>
                </div>
                """, unsafe_allow_html=True)

                with st.expander(f"✏️ {row['홈팀']} vs {row['원정팀']} 수동 입력", expanded=False):
                    sc1, sc2, sc3 = st.columns([1, 1, 1])
                    new_h = sc1.number_input("홈", min_value=0, value=int(row["홈점수"]), key=f"h_{slip['id']}_{idx}")
                    new_a = sc2.number_input("원정", min_value=0, value=int(row["원정점수"]), key=f"a_{slip['id']}_{idx}")
                    new_st = sc3.selectbox("상태", ["종료", "진행중", "예정", "적특"], key=f"s_{slip['id']}_{idx}")
                    if st.button("적용", key=f"btn_{slip['id']}_{idx}", use_container_width=True):
                        st.session_state.slips[s_idx]["df"].at[idx, "홈점수"] = new_h
                        st.session_state.slips[s_idx]["df"].at[idx, "원정점수"] = new_a
                        st.session_state.slips[s_idx]["df"].at[idx, "상태"] = {"종료": "manual_post", "진행중": "in", "예정": "pre", "적특": "canceled"}[new_st]
                        st.session_state.slips[s_idx]["df"].at[idx, "상세"] = f"수동({new_st})"
                        st.rerun()

            st.divider()
else:
    st.info("위 '➕ 새 조합 추가하기'를 열어 사진이나 텍스트로 조합을 추가해 보세요. 여러 조합을 계속 추가할 수 있습니다.")
