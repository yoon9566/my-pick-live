import io
import re
from datetime import datetime
import pandas as pd
import requests
import streamlit as st
from PIL import Image

try:
    from google import genai
    from google.genai import types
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
        if not line or line.startswith("#") or line.startswith("회차") or line.startswith("날짜") or line.startswith("```"):
            continue
        parts = [p.strip() for p in line.split("|")]
        if len(parts) < 8:
            continue

        # 새 형식: 회차 | 경기번호 | 날짜 | 리그 | 홈팀 | 원정팀 | 유형 | 선택 | 기준점 | 배당
        # 구 형식: 날짜 | 리그 | 홈팀 | 원정팀 | 유형 | 선택 | 기준점 | 배당 | ...
        is_old_format = bool(re.match(r"^\d{4}-\d{2}-\d{2}$", parts[0]))
        if is_old_format:
            round_no = "-"
            game_no = "-"
            date_str = parts[0]
            league = parts[1].upper()
            home_team = parts[2]
            away_team = parts[3]
            pick_type = parts[4]
            selection = parts[5]
            line_raw = parts[6]
            odds_raw = parts[7]
        else:
            if len(parts) < 10:
                continue
            round_no = re.sub(r"[^0-9]", "", parts[0]) or "-"
            game_no = re.sub(r"[^0-9]", "", parts[1]) or "-"
            date_str = parts[2]
            league = parts[3].upper()
            home_team = parts[4]
            away_team = parts[5]
            pick_type = parts[6]
            selection = parts[7]
            line_raw = parts[8]
            odds_raw = parts[9]

        try:
            line_val = float(line_raw) if line_raw not in ("", "-") else 0.0
        except ValueError:
            line_val = 0.0
        try:
            odds_val = float(odds_raw) if odds_raw not in ("", "-") else 1.0
        except ValueError:
            odds_val = 1.0

        rows.append({
            "회차": round_no,
            "경기번호": game_no,
            "날짜": date_str,
            "리그": league,
            "홈팀": home_team,
            "원정팀": away_team,
            "유형": pick_type,
            "선택": selection,
            "기준점": line_val,
            "배당": odds_val,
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
    형식: 회차 | 경기번호 | 날짜(YYYY-MM-DD) | 리그코드 | 홈팀(한글) | 원정팀(한글) | 유형 | 선택 | 기준점 | 배당

    규칙:
    - 회차: 용지에 적힌 회차 숫자만 (예: 146회차 -> 146). 없으면 -.
    - 경기번호: 각 경기 앞의 숫자만 (예: H 8339 -> 8339, H *8358 -> 8358). 없으면 -.
    - 날짜: 경기일자 또는 최종경기일자 (YYYY-MM-DD).
    - 리그코드: 축구/농구/배구/야구 등 추정되는 리그(EPL, UEL, UCL, NBA, KBL, WKBL, KBO, VLEAGUE 등). 모르면 ETC.
    - 유형: 승무패, 핸디캡, 언오버 중 하나. (H가 붙거나 +/- 숫자가 있으면 핸디캡, U/O는 언오버)
    - 선택: 승/패는 홈승/원정승/무, 언오버는 오버/언더로 변환.
    - 기준점: 핸디캡이나 언오버 숫자(예: -1.0, 1.0, 2.5), 일반 승무패는 0.
    - 배당: 소수점 배당률 (예: 2.23).
    """
    response = client.models.generate_content(model="gemini-3.5-flash-lite", contents=[prompt, img])
    return response.text


@st.cache_data(ttl=120)
def fetch_wisetoto_round(year: str, round_no: str):
    """방법 1: 와이즈토토 회차/경기번호 기반 결과 조회 (해외 IP 차단 시 빈 딕셔너리 반환)"""
    if not year or not round_no or round_no == "-":
        return {}
    url = f"https://www.wisetoto.com/util/gameinfo/get_proto_list.htm?game_category=pt1&game_year={year}&game_round={round_no}"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Referer": "https://www.wisetoto.com/index.htm?tab_type=proto",
    }
    games = {}
    try:
        res = requests.get(url, headers=headers, timeout=3)
        if res.status_code != 200:
            return {}
        data = res.json()
        if isinstance(data, list):
            for item in data:
                g_no = str(item.get("gm_ts", "") or item.get("game_no", "") or item.get("no", "")).strip()
                if not g_no:
                    continue
                h_sc = item.get("home_score", "")
                a_sc = item.get("away_score", "")
                st_str = str(item.get("game_state", "") or item.get("status", "")).strip()

                state = "pre"
                detail = "경기 예정"
                if any(k in st_str for k in ("종료", "FT", "END", "마감")) or (str(h_sc).isdigit() and str(a_sc).isdigit() and st_str in ("3", "4", "F")):
                    state = "post"
                    detail = "와이즈토토(종료)"
                elif any(k in st_str for k in ("취소", "적특", "연기")):
                    state = "canceled"
                    detail = "경기 취소"
                elif any(k in st_str for k in ("진행", "전반", "후반", "쿼터", "세트", "회")):
                    state = "in"
                    detail = st_str

                games[g_no] = {
                    "home_score": int(h_sc) if str(h_sc).isdigit() else 0,
                    "away_score": int(a_sc) if str(a_sc).isdigit() else 0,
                    "state": state,
                    "detail": detail,
                }
    except Exception:
        return {}
    return games


def fetch_scores_via_gemini_search(df: pd.DataFrame, target_indices: list, api_key: str):
    """방법 2: 와이즈토토에서 못 찾은 경기를 Gemini 구글 검색으로 일괄 조회"""
    if not HAS_GENAI or not api_key or not target_indices:
        return {}

    lines = []
    for idx in target_indices:
        r = df.loc[idx]
        round_info = f"프로토 {r['회차']}회차 {r['경기번호']}번" if r["회차"] != "-" and r["경기번호"] != "-" else ""
        lines.append(f"{idx} | {round_info} | {r['날짜']} | {r['홈팀']} vs {r['원정팀']}")

    prompt = (
        "아래 스포츠 경기들의 실제 경기 스코어와 진행 상태를 구글 검색으로 정확히 확인해서 출력해 줘.\n"
        "다른 설명은 절대 쓰지 말고, 반드시 아래 형식으로 한 줄씩만 출력해.\n"
        "형식: 번호 | 홈점수 | 원정점수 | 상태 | 상세\n"
        "- 번호: 입력된 맨 앞 숫자 그대로\n"
        "- 홈점수, 원정점수: 숫자 (아직 시작 전이면 0)\n"
        "- 상태: pre(예정), in(진행중), post(종료), canceled(취소/연기) 중 하나\n"
        "- 상세: 종료, 후반 75분, 경기 예정 등 짧은 상태 설명\n\n"
        + "\n".join(lines)
    )

    parsed = {}
    try:
        client = genai.Client(api_key=api_key)
        response = client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=prompt,
            config=types.GenerateContentConfig(
                tools=[types.Tool(google_search=types.GoogleSearch())]
            ),
        )
        for line in (response.text or "").strip().splitlines():
            parts = [p.strip() for p in line.split("|")]
            if len(parts) < 5:
                continue
            try:
                idx = int(re.sub(r"[^0-9]", "", parts[0]))
                h_sc = int(re.sub(r"[^0-9]", "", parts[1]) or 0)
                a_sc = int(re.sub(r"[^0-9]", "", parts[2]) or 0)
                st_val = parts[3].lower()
                if st_val not in ("pre", "in", "post", "canceled"):
                    st_val = "post" if "종료" in parts[4] else "pre"
                parsed[idx] = {
                    "home_score": h_sc,
                    "away_score": a_sc,
                    "state": st_val,
                    "detail": parts[4],
                }
            except Exception:
                continue
    except Exception as e:
        st.warning(f"구글 검색 조회 중 오류: {e}")
    return parsed


def update_slip_scores(df: pd.DataFrame, api_key: str):
    """1단계 와이즈토토 조회 -> 2단계 미해결 경기 구글 검색 자동 보완"""
    df = df.copy()
    unresolved = []

    for idx, row in df.iterrows():
        if row["상태"] == "manual_post":
            continue
        year = str(row["날짜"])[:4] if len(str(row["날짜"])) >= 4 else str(datetime.now().year)
        round_no = str(row.get("회차", "-"))
        game_no = str(row.get("경기번호", "-"))

        matched = None
        if round_no != "-" and game_no != "-":
            wt_games = fetch_wisetoto_round(year, round_no)
            matched = wt_games.get(game_no)

        if matched:
            df.at[idx, "홈점수"] = matched["home_score"]
            df.at[idx, "원정점수"] = matched["away_score"]
            df.at[idx, "상태"] = matched["state"]
            df.at[idx, "상세"] = matched["detail"]
        else:
            unresolved.append(idx)

    # 2단계: 와이즈토토에서 못 가져온 경기는 Gemini 구글 검색으로 일괄 조회
    if unresolved and api_key:
        search_results = fetch_scores_via_gemini_search(df, unresolved, api_key)
        for idx, res in search_results.items():
            if idx in df.index:
                df.at[idx, "홈점수"] = res["home_score"]
                df.at[idx, "원정점수"] = res["away_score"]
                df.at[idx, "상태"] = res["state"]
                df.at[idx, "상세"] = res["detail"]

    # 최종 적중/비적중 판정
    for idx, row in df.iterrows():
        st_eval = "post" if row["상태"] in ("post", "manual_post") else row["상태"]
        df.at[idx, "결과"] = evaluate_pick(
            row["유형"], row["선택"], row["기준점"], row["홈점수"], row["원정점수"], st_eval
        )
    return df


if "slips" not in st.session_state:
    st.session_state.slips = []

api_key = st.secrets.get("GEMINI_API_KEY", "")

st.title("⚽ My Pick Live")

with st.expander("➕ 새 조합 추가하기 (사진 / 텍스트 / 엑셀)", expanded=len(st.session_state.slips) == 0):
    c_name, c_bet = st.columns([2, 1])
    default_name = f"조합 #{len(st.session_state.slips) + 1}"
    slip_name = c_name.text_input("조합 이름", value=default_name)
    bet_amount = c_bet.number_input("배팅금(원)", min_value=0, value=10000, step=5000)

    tab1, tab2, tab3 = st.tabs(["📸 사진 올리기", "📋 텍스트 붙여넣기", "📊 엑셀 업로드"])

    with tab1:
        if not api_key:
            st.warning("사진 인식 및 결과 자동 조회를 쓰려면 Streamlit Secrets에 GEMINI_API_KEY를 등록해 주세요.")
        img_file = st.file_uploader("프로토 용지 또는 배팅 캡처 선택", type=["jpg", "jpeg", "png"])
        if img_file is not None and st.button("🔍 사진 읽어서 조합 추가", use_container_width=True, type="primary"):
            if not HAS_GENAI:
                st.error("google-genai 패키지가 설치되지 않았습니다.")
            elif not api_key:
                st.error("GEMINI_API_KEY가 설정되지 않았습니다.")
            else:
                with st.spinner("사진에서 회차·경기번호를 읽고 결과를 조회하는 중..."):
                    try:
                        extracted_text = extract_picks_from_image(img_file, api_key)
                        df_img = parse_text_picks(extracted_text)
                        if not df_img.empty:
                            df_img = update_slip_scores(df_img, api_key)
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
            placeholder="146 | 8339 | 2026-12-11 | UEL | 리가FC | 아탈란타 | 핸디캡 | 원정승 | 1.0 | 2.23",
        )
        if st.button("✅ 텍스트 조합 추가", use_container_width=True, type="primary"):
            df_new = parse_text_picks(raw_input)
            if not df_new.empty:
                with st.spinner("경기 결과 조회 중..."):
                    df_new = update_slip_scores(df_new, api_key)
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
            for col, default in [
                ("회차", "-"), ("경기번호", "-"), ("홈점수", 0), ("원정점수", 0),
                ("상태", "pre"), ("상세", "경기 예정"), ("결과", "예정")
            ]:
                if col not in df_xl.columns:
                    df_xl[col] = default
            with st.spinner("경기 결과 조회 중..."):
                df_xl = update_slip_scores(df_xl, api_key)
            st.session_state.slips.append({
                "id": datetime.now().strftime("%H%M%S%f"),
                "name": slip_name or default_name,
                "bet": bet_amount,
                "df": df_xl,
            })
            st.rerun()

if st.session_state.slips:
    b1, b2, b3 = st.columns([1.3, 1.1, 0.8])
    with b1:
        if st.button("🔄 전체 결과 갱신", use_container_width=True):
            fetch_wisetoto_round.clear()
            with st.spinner("와이즈토토 + 구글 검색으로 최신 결과 확인 중..."):
                for s_idx, slip in enumerate(st.session_state.slips):
                    st.session_state.slips[s_idx]["df"] = update_slip_scores(slip["df"], api_key)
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

    for s_idx, slip in enumerate(st.session_state.slips):
        df = slip["df"]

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
            meta_no = f"{row['회차']}회 #{row['경기번호']} · " if row.get("회차", "-") != "-" and row.get("경기번호", "-") != "-" else ""

            st.markdown(f"""
            <div class="pick-card {c_cls}">
                <div class="card-top">
                    <span>{meta_no}{row['날짜']} · {row['상세']}</span>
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
                    st_code = {"종료": "manual_post", "진행중": "in", "예정": "pre", "적특": "canceled"}[new_st]
                    st.session_state.slips[s_idx]["df"].at[idx, "상태"] = st_code
                    st.session_state.slips[s_idx]["df"].at[idx, "상세"] = f"수동({new_st})"
                    st_eval = "post" if st_code == "manual_post" else st_code
                    st.session_state.slips[s_idx]["df"].at[idx, "결과"] = evaluate_pick(
                        row["유형"], row["선택"], row["기준점"], new_h, new_a, st_eval
                    )
                    st.rerun()

        st.divider()
else:
    st.info("위 '➕ 새 조합 추가하기'를 열어 사진이나 텍스트로 조합을 추가해 보세요. 여러 조합을 계속 추가할 수 있습니다.")
