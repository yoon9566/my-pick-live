import io
import re
from datetime import datetime, timedelta
import pandas as pd
import requests
import streamlit as st

st.set_page_config(page_title="My Pick Live", page_icon="⚽", layout="centered")

# 모바일 최적화 CSS
st.markdown("""
<style>
.block-container { padding-top: 1.2rem; padding-bottom: 3rem; max-width: 600px; }
.pick-card {
    border-radius: 12px;
    padding: 14px 16px;
    margin-bottom: 12px;
    border: 1px solid #2e3440;
    background-color: #161b22;
    color: #f0f6fc;
}
.card-hit { border-left: 6px solid #2ea043; background-color: #0d2114; }
.card-miss { border-left: 6px solid #f85149; background-color: #261212; }
.card-void { border-left: 6px solid #8b949e; background-color: #1c2128; }
.card-live { border-left: 6px solid #d29922; background-color: #241e0e; }
.card-pre { border-left: 6px solid #388bfd; }

.card-top { display: flex; justify-content: space-between; font-size: 0.8rem; color: #8b949e; margin-bottom: 6px; }
.badge { padding: 2px 8px; border-radius: 999px; font-weight: 700; font-size: 0.75rem; color: white; }
.bg-hit { background-color: #2ea043; }
.bg-miss { background-color: #f85149; }
.bg-void { background-color: #6e7681; }
.bg-live { background-color: #d29922; }
.bg-pre { background-color: #388bfd; }

.match-row { display: flex; justify-content: space-between; align-items: center; font-size: 1.05rem; font-weight: 700; margin: 6px 0; }
.score-box { font-size: 1.25rem; font-weight: 800; letter-spacing: 1px; color: #ffffff; padding: 0 10px; }
.pick-info { font-size: 0.85rem; color: #c9d1d9; margin-top: 6px; padding-top: 6px; border-top: 1px solid #30363d; display: flex; justify-content: space-between; }
</style>
""", unsafe_allow_html=True)

# ESPN 지원 리그 매핑
LEAGUE_ENDPOINTS = {
    "EPL": ("soccer", "eng.1"),
    "LALIGA": ("soccer", "esp.1"),
    "SERIEA": ("soccer", "ita.1"),
    "BUNDESLIGA": ("soccer", "ger.1"),
    "LIGUE1": ("soccer", "fra.1"),
    "EREDIVISIE": ("soccer", "ned.1"),
    "UCL": ("soccer", "uefa.champions"),
    "UEL": ("soccer", "uefa.europa"),
    "KLEAGUE": ("soccer", "kor.1"),
    "NBA": ("basketball", "nba"),
    "MLB": ("baseball", "mlb"),
    "NHL": ("hockey", "nhl"),
}

def normalize_name(name: str) -> str:
    return re.sub(r"[^a-z0-9가-힣]", "", str(name).lower())

@st.cache_data(ttl=60)
def fetch_espn_scoreboard(league_code: str, date_str: str):
    """ESPN API에서 해당 날짜(전후 1일 포함)의 경기 목록을 가져옴"""
    if league_code not in LEAGUE_ENDPOINTS:
        return []
    sport, league = LEAGUE_ENDPOINTS[league_code]
    results = []
    try:
        base_dt = datetime.strptime(date_str, "%Y-%m-%d")
        # 시차 보정을 위해 전날~다음날 조회
        dates_to_check = [(base_dt + timedelta(days=d)).strftime("%Y%m%d") for d in (-1, 0, 1)]
    except Exception:
        dates_to_check = [datetime.now().strftime("%Y%m%d")]

    for d_str in dates_to_check:
        url = f"https://site.api.espn.com/apis/site/v2/sports/{sport}/{league}/scoreboard?dates={d_str}"
        try:
            res = requests.get(url, timeout=5)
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
                state = status_obj.get("state", "pre")  # pre, in, post
                detail = status_obj.get("shortDetail", "")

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
                    "state": state,
                    "detail": detail,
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

    # state == "post" (경기 종료)
    pt = str(pick_type).strip()
    sel = str(selection).strip()

    if "승무패" in pt or "일반" in pt:
        if h_score > a_score:
            actual = "홈승"
        elif h_score < a_score:
            actual = "원정승"
        else:
            actual = "무"
        return "적중" if sel == actual else "비적중"

    elif "핸디" in pt:
        adj_home = h_score + float(line)
        if adj_home > a_score:
            actual = "홈승"
        elif adj_home < a_score:
            actual = "원정승"
        else:
            return "적특"
        return "적중" if sel == actual else "비적중"

    elif "언오버" in pt or "언더오버" in pt:
        total = h_score + a_score
        if total > float(line):
            actual = "오버"
        elif total < float(line):
            actual = "언더"
        else:
            return "적특"
        return "적중" if sel == actual else "비적중"

    return "확인필요"

def parse_text_picks(raw_text: str):
    rows = []
    for line in raw_text.strip().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or line.startswith("날짜"):
            continue
        parts = [p.strip() for p in line.split("|")]
        if len(parts) < 8:
            continue
        rows.append({
            "날짜": parts[0],
            "리그": parts[1].upper(),
            "홈팀": parts[2],
            "원정팀": parts[3],
            "유형": parts[4],
            "선택": parts[5],
            "기준점": float(parts[6]) if parts[6] not in ("", "-") else 0.0,
            "배당": float(parts[7]) if parts[7] not in ("", "-") else 1.0,
            "영문홈팀": parts[8] if len(parts) > 8 else parts[2],
            "영문원정팀": parts[9] if len(parts) > 9 else parts[3],
            "홈점수": 0,
            "원정점수": 0,
            "상태": "pre",
            "상세": "경기 예정",
            "결과": "예정",
        })
    return pd.DataFrame(rows)

# 세션 상태 초기화
if "picks_df" not in st.session_state:
    st.session_state.picks_df = pd.DataFrame()

st.title("⚽ My Pick Live")

# 입력 영역 (접었다 폈다 가능)
with st.expander("📥 픽 붙여넣기 / 엑셀 불러오기", expanded=st.session_state.picks_df.empty):
    tab1, tab2 = st.tabs(["텍스트 붙여넣기", "엑셀 업로드"])
    with tab1:
        sample_placeholder = (
            "2026-12-12 | NBA | 레이커스 | 보스턴 | 핸디캡 | 홈승 | 4.5 | 1.85 | Lakers | Celtics\n"
            "2026-12-12 | EPL | 아스널 | 첼시 | 승무패 | 홈승 | 0 | 1.72 | Arsenal | Chelsea"
        )
        raw_input = st.text_area("제미나이 [복사용 픽]을 그대로 붙여넣으세요", height=140, placeholder=sample_placeholder)
        if st.button("✅ 픽 적용하기", use_container_width=True, type="primary"):
            df_new = parse_text_picks(raw_input)
            if not df_new.empty:
                st.session_state.picks_df = df_new
                st.rerun()
            else:
                st.warning("형식에 맞는 픽이 없습니다. 안내된 양식대로 붙여넣어 주세요.")

    with tab2:
        uploaded = st.file_uploader("엑셀 파일 (.xlsx) 선택", type=["xlsx"])
        if uploaded is not None:
            df_xl = pd.read_excel(uploaded)
            for col, default in [("영문홈팀", ""), ("영문원정팀", ""), ("홈점수", 0), ("원정점수", 0), ("상태", "pre"), ("상세", "경기 예정"), ("결과", "예정")]:
                if col not in df_xl.columns:
                    df_xl[col] = default
            st.session_state.picks_df = df_xl
            st.success("엑셀 불러오기 완료!")

# 메인 화면
if not st.session_state.picks_df.empty:
    col_r1, col_r2 = st.columns([1, 1])
    with col_r1:
        if st.button("🔄 실시간 스코어 갱신", use_container_width=True):
            fetch_espn_scoreboard.clear()
            st.rerun()
    with col_r2:
        output = io.BytesIO()
        st.session_state.picks_df.to_excel(output, index=False, engine="openpyxl")
        st.download_button(
            label="💾 결과 엑셀 저장",
            data=output.getvalue(),
            file_name=f"picks_result_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
        )

    df = st.session_state.picks_df.copy()

    # ESPN 자동 매칭
    for idx, row in df.iterrows():
        if row["상태"] == "manual_post":
            continue
        events = fetch_espn_scoreboard(str(row["리그"]).upper(), str(row["날짜"]))
        matched = match_game(row, events)
        if matched:
            df.at[idx, "홈점수"] = matched["home_score"]
            df.at[idx, "원정점수"] = matched["away_score"]
            df.at[idx, "상태"] = matched["state"]
            df.at[idx, "상세"] = matched["detail"]
        state_for_eval = "post" if df.at[idx, "상태"] in ("post", "manual_post") else df.at[idx, "상태"]
        df.at[idx, "결과"] = evaluate_pick(row["유형"], row["선택"], row["기준점"], df.at[idx, "홈점수"], df.at[idx, "원정점수"], state_for_eval)

    st.session_state.picks_df = df

    # 상단 요약 지표
    total_cnt = len(df)
    hit_cnt = (df["결과"] == "적중").sum()
    miss_cnt = (df["결과"] == "비적중").sum()
    void_cnt = (df["결과"] == "적특").sum()

    combo_odds = 1.0
    for _, r in df.iterrows():
        if r["결과"] == "비적중":
            combo_odds = 0.0
            break
        elif r["결과"] != "적특":
            combo_odds *= float(r["배당"])

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("전체", f"{total_cnt}경기")
    m2.metric("적중", f"{hit_cnt}", delta=None)
    m3.metric("비적중", f"{miss_cnt}", delta=None)
    m4.metric("조합배당", f"{combo_odds:.2f}배")

    st.divider()

    # 라이브스코어 스타일 카드 출력
    for idx, row in df.iterrows():
        res = row["결과"]
        if res == "적중":
            c_cls, b_cls = "card-hit", "bg-hit"
        elif res == "비적중":
            c_cls, b_cls = "card-miss", "bg-miss"
        elif res == "적특":
            c_cls, b_cls = "card-void", "bg-void"
        elif res == "진행중":
            c_cls, b_cls = "card-live", "bg-live"
        else:
            c_cls, b_cls = "card-pre", "bg-pre"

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

        # 국내 리그 등 수동 입력/수정용 접이식 메뉴
        with st.expander(f"✏️ {row['홈팀']} vs {row['원정팀']} 수동 스코어 입력", expanded=False):
            sc1, sc2, sc3 = st.columns([1, 1, 1])
            new_h = sc1.number_input("홈 점수", min_value=0, value=int(row["홈점수"]), key=f"h_{idx}")
            new_a = sc2.number_input("원정 점수", min_value=0, value=int(row["원정점수"]), key=f"a_{idx}")
            new_st = sc3.selectbox("상태", ["종료", "진행중", "예정", "적특"], key=f"s_{idx}")
            if st.button("적용", key=f"btn_{idx}", use_container_width=True):
                st.session_state.picks_df.at[idx, "홈점수"] = new_h
                st.session_state.picks_df.at[idx, "원정점수"] = new_a
                st.session_state.picks_df.at[idx, "상태"] = {"종료": "manual_post", "진행중": "in", "예정": "pre", "적특": "canceled"}[new_st]
                st.session_state.picks_df.at[idx, "상세"] = f"수동({new_st})"
                st.rerun()
else:
    st.info("위 상자를 열어 제가 드린 [복사용 픽]을 붙여넣거나 엑셀 파일을 올려주세요.")
