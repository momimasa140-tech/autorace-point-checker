import json
import re
from datetime import datetime, timezone, timedelta
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

JST = timezone(timedelta(hours=+9), 'JST')
now_jst = datetime.now(JST)
today_str = now_jst.strftime('%Y-%m-%d')

TRACKS = {
    "kawaguchi": "川口",
    "isesaki": "伊勢崎",
    "hamamatsu": "浜松",
    "iizuka": "飯塚",
    "sanyo": "山陽",
}

def normalize_name(name):
    """スペースを除去して選手名の照合精度を上げる"""
    return re.sub(r'[\s ]+', '', name).strip()

def judge_time_band(start_time_str):
    try:
        hour = int(start_time_str.split(":")[0])
        if hour < 11:
            return "morning"
        elif hour < 17:
            return "day"
        elif hour < 21:
            return "nighter"
        else:
            return "midnight"
    except Exception:
        return "day"

def fetch_ranking_points(page):
    """公式ランキングページから 選手名 -> 審査ポイント の辞書を作成"""
    name_to_point = {}
    ranking_url = "https://autorace.jp/race_info/Ranking"
    try:
        print(f"[DEBUG] Opening ranking page: {ranking_url}")
        page.goto(ranking_url, wait_until="networkidle", timeout=30000)
        page.wait_for_timeout(2000)

        # S級・A級・B級などのタブやページ送りがあれば順番に読み込む
        soup = BeautifulSoup(page.content(), "html.parser")
        pt_re = re.compile(r'(?<!\d)(\d{2,3}\.\d{3})(?!\d)')

        for tr in soup.find_all("tr"):
            cells = [c.get_text(" ", strip=True) for c in tr.find_all(["td", "th"])]
            row_txt = " | ".join(cells)
            pm = pt_re.search(row_txt)
            if not pm:
                continue
            point = float(pm.group(1))
            # 選手名らしい日本語セルを探す
            for c in cells:
                clean = normalize_name(c)
                if 2 <= len(clean) <= 8 and re.fullmatch(r'[一-龥ぁ-んァ-ヶ々ヶ]+', clean):
                    if clean not in ["川口", "伊勢崎", "浜松", "飯塚", "山陽", "審査ポイント"]:
                        name_to_point[clean] = point
                        break

        print(f"[DEBUG] Loaded {len(name_to_point)} players from ranking page")
        if len(name_to_point) == 0:
            # 0件だった場合のみ、ランキングページの構造確認用ログを1行出力
            sample_trs = [tr.get_text(" | ", strip=True) for tr in soup.find_all("tr") if len(tr.get_text(strip=True)) > 10]
            print(f"[DEBUG] Ranking sample TRs: {sample_trs[:3]}")
    except Exception as e:
        print(f"[DEBUG] Ranking fetch error: {e}")
    return name_to_point

def parse_race_page(html, track_id, track_name, race_num, name_to_point):
    soup = BeautifulSoup(html, "html.parser")
    page_text = soup.get_text(" ", strip=True)

    t_match = re.search(r'発走予定時刻[^\d]*(\d{1,2}:\d{2})', page_text) or re.search(r'(\d{1,2}:\d{2})', page_text)
    start_time = t_match.group(1) if t_match else "15:00"

    title_match = re.search(r'(予選|一般戦|選抜戦|準決勝戦|優勝戦|特別予選|オープン戦)', page_text)
    race_title = title_match.group(1) if title_match else "予選"

    racers = []
    seen_cars = set()
    rank_re = re.compile(r'([SAB]-\d{1,3})')

    for tr in soup.find_all("tr"):
        cells = [c.get_text(" ", strip=True) for c in tr.find_all(["td", "th"])]
        if len(cells) < 5:
            continue
        row_txt = " | ".join(cells)
        rm = rank_re.search(row_txt)
        if not rm:
            continue

        # 先頭セルから車番を取得
        if not cells[0].isdigit() or not (1 <= int(cells[0]) <= 8):
            continue
        car_no = int(cells[0])
        if car_no in seen_cars:
            continue

        raw_name = cells[1]
        norm_name = normalize_name(raw_name)
        rank = rm.group(1)

        # ランキング辞書から審査ポイントを取得
        point = name_to_point.get(norm_name)
        if point is None:
            continue

        seen_cars.add(car_no)
        racers.append({
            "car": car_no,
            "name": raw_name,
            "lg": track_name,
            "rank": rank,
            "point": point
        })

    if len(racers) >= 2:
        return {
            "id": f"{track_id}_{race_num}R",
            "track": track_name,
            "raceNumber": race_num,
            "raceTitle": race_title,
            "timeBand": judge_time_band(start_time),
            "startTime": start_time,
            "racers": racers
        }
    return None

def fetch_with_playwright():
    races_result = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(locale="ja-JP")

        # 1. ランキングページから全選手の審査ポイント辞書を取得
        name_to_point = fetch_ranking_points(page)

        # 2. トップページから本日開催の場を特定
        print("[DEBUG] Opening https://autorace.jp/ ...")
        page.goto("https://autorace.jp/", wait_until="networkidle", timeout=30000)
        links = page.eval_on_selector_all("a[href]", "els => els.map(e => e.href)")
        program_links = sorted(set(l for l in links if "Program" in l and today_str in l))
        print(f"[DEBUG] Found {len(program_links)} program links")

        active_tracks = {}
        for l in program_links:
            for tid, tname in TRACKS.items():
                if tid in l.lower():
                    active_tracks[tid] = tname

        if not active_tracks:
            active_tracks = TRACKS

        # 3. 各場の1R〜12Rを取得
        for track_id, track_name in active_tracks.items():
            for race_num in range(1, 13):
                url = f"https://autorace.jp/race_info/Program/{track_id}/{today_str}_{race_num}"
                try:
                    page.goto(url, wait_until="networkidle", timeout=20000)
                    page.wait_for_timeout(1000)
                    r = parse_race_page(page.content(), track_id, track_name, race_num, name_to_point)
                    if not r:
                        if race_num == 1:
                            print(f"[DEBUG] {track_name} 1R: no matched racers")
                        break
                    races_result.append(r)
                    print(f"[DEBUG] {track_name} {race_num}R: OK ({len(r['racers'])} racers)")
                except Exception as e:
                    print(f"[DEBUG] Error on {track_name} {race_num}R: {e}")
                    break

        browser.close()

    output = {
        "date": today_str,
        "updatedAt": now_jst.strftime('%Y-%m-%d %H:%M:%S JST'),
        "races": races_result
    }
    with open("data.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    print(f"[DEBUG] Finished. Saved {len(races_result)} races.")

if __name__ == "__main__":
    fetch_with_playwright()
