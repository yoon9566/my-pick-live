import io
import re
import unicodedata
from datetime import datetime, timedelta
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

/* 상단 요약 바 */
.summary-bar {
    background-color: #161b22;
    border: 1px solid #30363d;
    border-radius: 12px;
    padding: 10px 14px;
    margin-bottom: 10px;
    display: flex;
    justify-content: space-between;
    align-items: center;
    font-size: 0.85rem;
    color: #c9d1d9;
}

/* 조합 아이콘 칩 (st.radio 가로형 커스텀) */
div[role="radiogroup"] {
    display: flex;
    flex-direction: row;
    flex-wrap: wrap;
    gap: 8px;
    margin-top: 4px;
    margin-bottom: 12px;
}
div[role="radiogroup"] label {
    background-color: #161b22 !important;
    border: 1.5px solid #30363d !important;
    border-radius: 12px !important;
    padding: 8px 13px !important;
    margin: 0 !important;
    cursor: pointer;
    transition: all 0.15s ease;
}
div[role="radiogroup"] label:has(input:checked) {
    background-color: #1f6feb !important;
    border-color: #58a6ff !important;
    color: #ffffff !important;
    font-weight: 700 !important;
    box-shadow: 0 2px 8px rgba(31, 111, 235, 0.35);
}
div[role="radiogroup"] label > div:first-child {
    display: none !important;
}
div[role="radiogroup"] label p {
    font-size: 0.88rem !important;
    margin: 0 !important;
    color: inherit !important;
}

/* 경기 카드 */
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
    "ETC": ["NBA", "UEL", "UECL", "UCL", "EPL", "LALIGA", "SERIEA", "BUNDESLIGA", "LIGUE1"],
    "EPL": ["UCL", "UEL", "UECL"],
    "LALIGA": ["UCL", "UEL", "UECL"],
    "SERIEA": ["UCL", "UEL", "UECL"],
    "BUNDESLIGA": ["UCL", "UEL", "UECL"],
    "LIGUE1": ["UCL", "UEL", "UECL"],
    "EREDIVISIE": ["UCL", "UEL", "UECL"],
    "NBA": [],
    "MLB": [],
    "NHL": [],
    "KLEAGUE": [],
}


def normalize_name(name: str) -> str:
    s = str(name).lower()
    s = s.replace("ı", "i").replace("ø", "o").replace("ł", "l").replace("ß", "ss")
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9가-힣]", "", s)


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
            res = requests.get(url, timeout=3)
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


def is_team_match(key: str, names: list) -> bool:
    if not key or len(key) < 3:
        return False
    return any(key in n or n in key for n in names if n and len(n) >= 3)


def match_espn_game(row, events):
    h_key = normalize_name(row.get("영문홈팀") or row.get("홈팀"))
    a_key = normalize_name(row.get("영문원정팀") or row.get("원정팀"))

    for ev in events:
        ev_h = [normalize_name(n) for n in ev["home_names"]]
        ev_a = [normalize_name(n) for n in ev["away_names"]]
        if is_team_match(h_key, ev_h) and is_team_match(a_key, ev_a):
            return ev

    partial = []
    for ev in events:
        ev_h = [normalize_name(n) for n in ev["home_names"]]
        ev_a = [normalize_name(n) for n in ev["away_names"]]
        if is_team_match(h_key, ev_h) or is_team_match(a_key, ev_a):
            partial.append(ev)
    if len(partial) == 1:
        return partial[0]

    return None


def find_espn_with_fallback(row):
    primary = str(row.get("리그", "ETC")).upper()
    date_str = str(row["날짜"])
    candidates = ([primary] if primary in LEAGUE_ENDPOINTS else []) + FALLBACK_GROUPS.get(primary, [])
    seen = set()
    for lg in candidates:
        if lg in seen or lg not in LEAGUE_ENDPOINTS:
            continue
        seen.add(lg)
        events = fetch_espn_scoreboard(lg, date_str)
        matched = match_espn_game(row, events)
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
    detected_bet = None

    for line in raw_text.strip().splitlines():
        line = line.strip().strip("|").strip()
        if not line or line.startswith("#") or line.startswith("회차") or line.startswith("날짜") or line.startswith("```") or line.startswith("---"):
            continue

        if line.upper().startswith("BET"):
            digits = re.sub(r"[^0-9]", "", line)
            if digits:
                detected_bet = int(digits)
            continue

        parts = [p.strip() for p in line.split("|")]
        if len(parts) < 8:
            continue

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
            eng_home = parts[8] if len(parts) > 8 else home_team
            eng_away = parts[9] if len(parts) > 9 else away_team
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
            eng_home = parts[10] if len(parts) > 10 else home_team
            eng_away = parts[11] if len(parts) > 11 else away_team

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
            "영문홈팀": eng_home,
            "영문원정팀": eng_away,
            "홈점수": 0,
            "원정점수": 0,
            "상태": "pre",
            "상세": "경기 예정",
            "결과": "예정",
        })
    return pd.DataFrame(rows), detected_bet


def extract_picks_from_image(image_file, api_key: str):
    client = genai.Client(api_key=api_key)
    img = Image.open(image_file)
    today_dt = datetime.now()
    today_str = today_dt.strftime("%Y-%m-%d")
    curr_year = today_dt.strftime("%Y")

    prompt = f"""
    오늘 날짜는 {today_str}입니다.
    이 프로토/스포츠토토 용지(또는 라이브스코어 가상영수증) 사진을 읽어서 각 경기를 아래 형식으로 한 줄씩 출력해 줘.
    다른 설명이나 인사말은 절대 쓰지 말고, 오직 데이터 줄만 출력해.
    만약 용지에 베팅금액(개별투표금액, 총투표금액 등)이 적혀 있으면 맨 마지막 줄에 'BET: 숫자' 형식으로 한 줄 추가해 줘(예: BET: 20000).
    형식: 회차 | 경기번호 | 날짜(YYYY-MM-DD) | 리그코드 | 홈팀(한글) | 원정팀(한글) | 유형 | 선택 | 기준점 | 배당 | 영문홈팀 | 영문원정팀

    규칙:
    - 회차: 용지에 적힌 회차 숫자만 (예: 147회차 -> 147). 없으면 -.
    - 경기번호: 각 경기 앞의 숫자만 (예: 8298 -> 8298, U 8484 -> 8484, H 8499 -> 8499). 없으면 -.
    - 날짜: 용지에 연도(YYYY)가 적혀 있으면 그 연도를 쓰고, '12/11 08:43'처럼 월/일만 적혀 있으면 반드시 올해 연도({curr_year}년)를 붙여서 '{curr_year}-12-11' 형식으로 출력해. 절대 과거 연도(2024, 2025)를 쓰지 마.
    - 리그코드: EPL, LALIGA, SERIEA, BUNDESLIGA, LIGUE1, EREDIVISIE, UCL, UEL, UECL, KLEAGUE, NBA, MLB, NHL, KBO, KBL, WKBL, VLEAGUE, ETC 중 하나. (댈러스·포틀랜드·워싱턴·인디애나·피닉스·오클라호마 등 미국 농구팀이면 반드시 NBA)
    - 유형: 승무패, 핸디캡, 언오버 중 하나. (H가 붙거나 +/- 숫자가 있으면 핸디캡, U가 붙거나 오버/언더가 있으면 언오버)
    - 선택: 승/패는 홈승/원정승/무, 언오버는 오버/언더로 변환.
    - 기준점: 핸디캡이나 언오버 숫자(예: +2.5 -> 2.5, -1.0 -> -1.0, 233.5 -> 233.5), 일반 승무패는 0.
    - 배당: 소수점 배당률 (예: 1.73).
    - 영문홈팀, 영문원정팀: ESPN에서 검색되는 표준 영문 팀명 (예: 댈러스 -> Dallas Mavericks, 포틀랜드 -> Portland Trail Blazers, 워싱턴 -> Washington Wizards, 인디애나 -> Indiana Pacers, 피닉스 -> Phoenix Suns, 오클라호마 -> Oklahoma City Thunder, D자그레 -> Dinamo Zagreb, 리가FC -> RFS, 베식타시 -> Besiktas).
    """
    response = client.models.generate_content(model="gemini-3.5-flash-lite", contents=[prompt, img])
    return response.text


@st.cache_data(ttl=120)
def fetch_wisetoto_round(year: str, round_no: str):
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
    if not HAS_GENAI or not api_key or not target_indices:
        return {}

    lines = []
    for idx in target_indices:
        r = df.loc[idx]
        try:
            dt_obj = datetime.strptime(str(r["날짜"]), "%Y-%m-%d")
            prev_dt = (dt_obj - timedelta(days=1)).strftime("%Y-%m-%d")
            date_hint = f"{prev_dt} ~ {r['날짜']}"
        except Exception:
            date_hint = str(r["날짜"])
        eng_hint = f"({r.get('영문홈팀', '')} vs {r.get('영문원정팀', '')})" if r.get("영문홈팀") else ""
        lines.append(f"{idx} | {date_hint} | {r['홈팀']} vs {r['원정팀']} {eng_hint}")

    prompt = (
        "아래 스포츠 경기들의 실제 경기 최종 스코어 또는 현재 진행 스코어를 구글 검색으로 찾아서 출력해 줘.\n"
        "한국 시간(KST) 오전/새벽 경기는 현지 날짜가 하루 전이므로 제시된 날짜 범위에서 검색해.\n"
        "마크다운 표(|---|)나 인사말은 절대 쓰지 말고, 반드시 아래 형식으로만 한 줄씩 출력해.\n"
        "형식: 번호 | 홈점수 | 원정점수 | 상태 | 상세\n"
        "- 번호: 맨 앞 숫자 그대로\n"
        "- 홈점수, 원정점수: 정수 (시작 전이면 0)\n"
        "- 상태: pre(예정), in(진행중), post(종료), canceled(취소) 중 하나\n"
        "- 상세: 종료, 4쿼터, 경기 예정 등 짧은 상태\n\n"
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
        for raw_line in (response.text or "").strip().splitlines():
            line = raw_line.strip().strip("|").strip()
            if not line or line.startswith("---") or line.startswith("번호"):
                continue
            parts = [p.strip() for p in line.split("|")]
            if len(parts) < 5:
                continue
            try:
                idx_str = re.sub(r"[^0-9]", "", parts[0])
                if not idx_str:
                    continue
                idx = int(idx_str)
                h_sc = int(re.sub(r"[^0-9]", "", parts[1]) or 0)
                a_sc = int(re.sub(r"[^0-9]", "", parts[2]) or 0)
                st_val = parts[3].lower()
                if st_val not in ("pre", "in", "post", "canceled"):
                    st_val = "post" if "종료" in parts[4] or "ft" in parts[4].lower() else "pre"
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
    df = df.copy()
    unresolved = []

    for idx, row in df.iterrows():
        if row["상태"] == "manual_post":
            continue

        matched_espn, matched_lg = find_espn_with_fallback(row)
        if matched_espn:
            df.at[idx, "리그"] = matched_lg
            df.at[idx, "홈점수"] = matched_espn["home_score"]
            df.at[idx, "원정점수"] = matched_espn["away_score"]
            df.at[idx, "상태"] = matched_espn["state"]
            df.at[idx, "상세"] = matched_espn["detail"]
            continue

        year = str(row["날짜"])[:4] if len(str(row["날짜"])) >= 4 else str(datetime.now().year)
        round_no = str(row.get("회차", "-"))
        game_no = str(row.get("경기번호", "-"))
        matched_wt = None
        if round_no != "-" and game_no != "-":
            wt_games = fetch_wisetoto_round(year, round_no)
            matched_wt = wt_games.get(game_no)

        if matched_wt:
            df.at[idx, "홈점수"] = matched_wt["home_score"]
            df.at[idx, "원정점수"] = matched_wt["away_score"]
            df.at[idx, "상태"] = matched_wt["state"]
            df.at[idx, "상세"] = matched_wt["detail"]
        else:
            unresolved.append(idx)

    if unresolved and api_key:
        search_results = fetch_scores_via_gemini_search(df, unresolved, api_key)
        for idx, res in search_results.items():
            if idx in df.index:
                df.at[idx, "홈점수"] = res["home_score"]
                df.at[idx, "원정점수"] = res["away_score"]
                df.at[idx, "상태"] = res["state"]
                df.at[idx, "상세"] = res["detail"]

    for idx, row in df.iterrows():
        st_eval = "post" if row["상태"] in ("post", "manual_post") else row["상태"]
        df.at[idx, "결과"] = evaluate_pick(
            row["유형"], row["선택"], row["기준점"], row["홈점수"], row["원정점수"], st_eval
        )
    return df


def calc_slip_summary(slip: dict):
    df = slip["df"]
    combo_odds = 1.0
    has_miss = (df["결과"] == "비적중").any()
    all_done = df["결과"].isin(["적중", "비적중", "적특"]).all()

    if has_miss:
        combo_odds = 0.0
        status_icon = "❌"
        status_text = "❌ 미적중"
    else:
        for _, r in df.iterrows():
            if r["결과"] != "적특":
                combo_odds *= float(r["배당"])
        if all_done:
            status_icon = "✅"
            status_text = "✅ 올킬 적중!"
        else:
            status_icon = "⏳"
            status_text = "⏳ 진행중"

    est_win = int(slip["bet"] * combo_odds)
    return combo_odds, est_win, status_icon, status_text


def render_slip_detail(s_idx: int, slip: dict):
    df = slip["df"]
    combo_odds, est_win, _, status_text = calc_slip_summary(slip)

    h_col1, h_col2 = st.columns([4, 1])
    with h_col1:
        st.markdown(f"### 📁 {slip['name']}  `{status_text}`")
        st.caption(f"{len(df)}폴더 · 배팅 **{slip['bet']:,}원** · 조합배당 **{combo_odds:.2f}배** · 예상당첨 **{est_win:,}원**")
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


if "slips" not in st.session_state:
    st.session_state.slips = []

api_key = st.secrets.get("GEMINI_API_KEY", "")

st.title("⚽ My Pick Live")

with st.expander("➕ 새 조합 추가하기 (사진 여러 장 / 텍스트 / 엑셀)", expanded=len(st.session_state.slips) == 0):
    c_name, c_bet = st.columns([2, 1])
    next_num = len(st.session_state.slips) + 1
    default_name = f"조합 #{next_num}"
    slip_name = c_name.text_input("조합 이름 (여러 장은 자동 번호)", value=default_name)
    bet_amount = c_bet.number_input("기본 배팅금(원)", min_value=0, value=10000, step=5000)

    tab1, tab2, tab3 = st.tabs(["📸 사진 올리기 (여러 장 가능)", "📋 텍스트 붙여넣기", "📊 엑셀 업로드"])

    with tab1:
        if not api_key:
            st.warning("사진 인식 및 결과 조회를 쓰려면 Streamlit Secrets에 GEMINI_API_KEY를 등록해 주세요.")
        img_files = st.file_uploader(
            "프로토 용지 또는 배팅 캡처 선택 (여러 장 한 번에 선택 가능)",
            type=["jpg", "jpeg", "png"],
            accept_multiple_files=True,
        )
        if img_files and st.button(f"🔍 사진 {len(img_files)}장 읽어서 조합 추가", use_container_width=True, type="primary"):
            if not HAS_GENAI:
                st.error("google-genai 패키지가 설치되지 않았습니다.")
            elif not api_key:
                st.error("GEMINI_API_KEY가 설정되지 않았습니다.")
            else:
                added_count = 0
                progress_bar = st.progress(0, text="사진 분석 준비 중...")
                for i, img_f in enumerate(img_files):
                    progress_bar.progress(int((i / len(img_files)) * 100), text=f"📸 {i+1}/{len(img_files)}번째 사진 읽고 결과 조회 중...")
                    try:
                        extracted_text = extract_picks_from_image(img_f, api_key)
                        df_img, detected_bet = parse_text_picks(extracted_text)
                        if not df_img.empty:
                            df_img = update_slip_scores(df_img, api_key)
                            cur_idx = len(st.session_state.slips) + 1
                            if len(img_files) == 1:
                                final_name = slip_name or f"조합 #{cur_idx}"
                            else:
                                base_label = slip_name if slip_name and slip_name != default_name else "조합"
                                final_name = f"{base_label} #{cur_idx}" if base_label == "조합" else f"{base_label}-{i+1}"

                            final_bet = detected_bet if (bet_amount == 10000 and detected_bet) else bet_amount
                            st.session_state.slips.append({
                                "id": f"{datetime.now().strftime('%H%M%S%f')}_{i}",
                                "name": final_name,
                                "bet": final_bet,
                                "df": df_img,
                            })
                            added_count += 1
                        else:
                            st.warning(f"{i+1}번째 사진에서 경기를 인식하지 못했습니다.")
                    except Exception as e:
                        st.error(f"{i+1}번째 사진 인식 중 오류: {e}")
                progress_bar.empty()
                if added_count > 0:
                    st.rerun()

    with tab2:
        raw_input = st.text_area(
            "제미나이 [복사용 픽]을 붙여넣으세요",
            height=130,
            placeholder="147 | 8298 | 2026-12-11 | NBA | 댈러스 | 포틀랜드 | 승무패 | 홈승 | 0 | 1.73 | Dallas Mavericks | Portland Trail Blazers",
        )
        if st.button("✅ 텍스트 조합 추가", use_container_width=True, type="primary"):
            df_new, detected_bet = parse_text_picks(raw_input)
            if not df_new.empty:
                with st.spinner("경기 결과 조회 중..."):
                    df_new = update_slip_scores(df_new, api_key)
                final_bet = detected_bet if (bet_amount == 10000 and detected_bet) else bet_amount
                st.session_state.slips.append({
                    "id": datetime.now().strftime("%H%M%S%f"),
                    "name": slip_name or default_name,
                    "bet": final_bet,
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
                ("회차", "-"), ("경기번호", "-"), ("영문홈팀", ""), ("영문원정팀", ""),
                ("홈점수", 0), ("원정점수", 0), ("상태", "pre"), ("상세", "경기 예정"), ("결과", "예정")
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
    # 상단 액션 버튼
    b1, b2, b3 = st.columns([1.3, 1.1, 0.8])
    with b1:
        if st.button("🔄 전체 결과 갱신", use_container_width=True):
            fetch_espn_scoreboard.clear()
            fetch_wisetoto_round.clear()
            with st.spinner("실시간 스코어 및 결과 확인 중..."):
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

    # 전체 조합 합산 요약 바
    total_bet = sum(s["bet"] for s in st.session_state.slips)
    total_est = sum(calc_slip_summary(s)[1] for s in st.session_state.slips)
    st.markdown(f"""
    <div class="summary-bar">
        <span>총 <b>{len(st.session_state.slips)}개 조합</b></span>
        <span>총 배팅 <b>{total_bet:,}원</b></span>
        <span>예상 당첨 <b>{total_est:,}원</b></span>
    </div>
    """, unsafe_allow_html=True)

    # 간단한 아이콘 버튼 바 (누르면 해당 조합만 크게 표시)
    chip_labels = []
    for i, s in enumerate(st.session_state.slips):
        _, _, icon, _ = calc_slip_summary(s)
        short_title = s["name"].replace("조합 #", "조합 ")
        chip_labels.append(f"📁 {short_title} {icon}")
    chip_labels.append("📑 전체보기")

    selected_chip = st.radio(
        "조합 선택",
        options=chip_labels,
        horizontal=True,
        label_visibility="collapsed",
        key="slip_selector_chips",
    )

    if selected_chip == "📑 전체보기":
        for s_idx, slip in enumerate(st.session_state.slips):
            render_slip_detail(s_idx, slip)
            st.divider()
    else:
        sel_idx = chip_labels.index(selected_chip)
        if sel_idx < len(st.session_state.slips):
            render_slip_detail(sel_idx, st.session_state.slips[sel_idx])
else:
    st.info("위 '➕ 새 조합 추가하기'를 열어 프로토 용지 사진을 여러 장 한 번에 올려보세요!")
