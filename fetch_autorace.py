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

def parse_race_page(html, track_id, track_name, race_num, debug_dump=False):
    soup = BeautifulSoup(html, "html.parser")
    page_text = soup.get_text(" ", strip=True)

    # 発走時刻
    t_match = re.search(r'発走予定時刻[^\d]*(\d{1,2}:\d{2})', page_text) or re.search(r'(\d{1,2}:\d{2})', page_text)
    start_time = t_match.group(1) if t_match else "15:00"

    # レース名
    title_match = re.search(r'(予選|一般戦|選抜戦|準決勝戦|優勝戦|特別予選|オープン戦)', page_text)
    race_title = title_match.group(1) if title_match else "予選"

    racers = []
    seen_cars = set()

    # ランク（S-3 / S3 / A-119 / A119 等）と審査ポイント（例: 138.192）を柔軟に探索
    rank_pattern = re.compile(r'\b([SAB]-?\d{1,3})\b')
    pt_pattern = re.compile(r'\b(\d{2,3}\.\d{3})\b')

    # tr だけでなく div/li などのブロックも対象にする
    candidates = soup.find_all("tr")
    if not any(pt_pattern.search(c.get_text(" ", strip=True)) for c in candidates):
        candidates = soup.find_all(["tr", "div", "li"])

    for el in candidates:
        # 大きすぎる親コンテナはスキップ
        txt = el.get_text(" ", strip=True)
        if len(txt) > 400 or len(txt) < 10:
            continue

        rank_m = rank_pattern.search(txt)
        pt_m = pt_pattern.search(txt)
        if not (rank_m and pt_m):
            continue

        rank = rank_m.group(1)
        point = float(pt_m.group(1))

        car_m = re.match(r'^([1-8])\b', txt)
        car_no = int(car_m.group(1)) if car_m else (len(racers) + 1)
        if car_no in seen_cars or car_no > 8:
            continue

        # 選手名の抽出（日本語2〜8文字）
        name = f"{car_no}号車選手"
        name_candidates = re.findall(r'[一-龥々ヶ]{1,4}[\s ]*[一-龥ぁ-んァ-ヶ々]{1,4}', txt)
        for nc in name_candidates:
            clean_nc = nc.strip()
            if clean_nc not in ["川口", "伊勢崎", "浜松", "飯塚", "山陽", "予選", "一般戦", "準決勝戦", "優勝戦", "審査ポイント", "発走予定時刻"]:
                name = clean_nc
                break

        seen_cars.add(car_no)
        racers.append({
            "car": car_no,
            "name": name,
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

    if debug_dump:
        print(f"[DEBUG] {track_name} {race_num}R sample text (first 300 chars): {page_text[:300]}")
        pts = pt_pattern.findall(page_text)
        ranks = rank_pattern.findall(page_text)
        print(f"[DEBUG] Found points in page: {pts[:8]}, Found ranks in page: {ranks[:8]}")
    return None

def fetch_with_playwright():
    races_result = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(locale="ja-JP")

        print("[DEBUG] Opening https://autorace.jp/ ...")
        page.goto("https://autorace.jp/", wait_until="networkidle", timeout=30000)
        links = page.eval_on_selector_all("a[href]", "els => els.map(e => e.href)")
        program_links = sorted(set(l for l in links if "Program" in l and today_str in l))
        print(f"[DEBUG] Found {len(program_links)} program links on top page")

        active_tracks = {}
        for l in program_links:
            for tid, tname in TRACKS.items():
                if tid in l.lower():
                    active_tracks[tid] = tname

        if not active_tracks:
            active_tracks = TRACKS

        for track_id, track_name in active_tracks.items():
            first_url = f"https://autorace.jp/race_info/Program/{track_id}/{today_str}_1"
            print(f"[DEBUG] Checking {track_name}: {first_url}")
            try:
                page.goto(first_url, wait_until="networkidle", timeout=25000)
                # JavaScriptによる表の描画完了を確実に待つ
                page.wait_for_timeout(2000)
                html = page.content()
                r1 = parse_race_page(html, track_id, track_name, 1, debug_dump=True)
                if not r1:
                    continue

                races_result.append(r1)
                print(f"[DEBUG] {track_name} 1R: OK ({len(r1['racers'])} racers)")

                for race_num in range(2, 13):
                    url = f"https://autorace.jp/race_info/Program/{track_id}/{today_str}_{race_num}"
                    page.goto(url, wait_until="networkidle", timeout=20000)
                    page.wait_for_timeout(1000)
                    r = parse_race_page(page.content(), track_id, track_name, race_num)
                    if not r:
                        break
                    races_result.append(r)
                    print(f"[DEBUG] {track_name} {race_num}R: OK")
            except Exception as e:
                print(f"[DEBUG] Error on {track_name}: {e}")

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
