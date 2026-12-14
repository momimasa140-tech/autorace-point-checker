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

def parse_race_page(html, track_id, track_name, race_num):
    soup = BeautifulSoup(html, "html.parser")
    page_text = soup.get_text(" ", strip=True)

    t_match = re.search(r'発走予定時刻[^\d]*(\d{1,2}:\d{2})', page_text) or re.search(r'(\d{1,2}:\d{2})', page_text)
    start_time = t_match.group(1) if t_match else "15:00"

    title_match = re.search(r'(予選|一般戦|選抜戦|準決勝戦|優勝戦|特別予選|オープン戦)', page_text)
    race_title = title_match.group(1) if title_match else "予選"

    racers = []
    for tr in soup.find_all("tr"):
        row_txt = tr.get_text(" ", strip=True)
        rank_m = re.search(r'([SAB]-\d{1,3})', row_txt)
        pt_m = re.search(r'(\d{2,3}\.\d{3})', row_txt)
        if not (rank_m and pt_m):
            continue

        rank = rank_m.group(1)
        point = float(pt_m.group(1))
        car_m = re.match(r'^([1-8])\b', row_txt)
        car_no = int(car_m.group(1)) if car_m else (len(racers) + 1)

        cells = [c.get_text(" ", strip=True) for c in tr.find_all(["td", "th"])]
        name = f"{car_no}号車選手"
        for c in cells:
            if re.search(r'[一-龥ぁ-んァ-ヶ]{2,5}\s*[一-龥ぁ-んァ-ヶ]{1,5}', c):
                clean_name = re.sub(r'[SAB]-\d{1,3}.*', '', c)
                clean_name = re.sub(r'^[1-8]\s*', '', clean_name).strip()
                if 2 <= len(clean_name) <= 10 and not re.search(r'\d', clean_name):
                    name = clean_name
                    break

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
    return None

def fetch_with_playwright():
    races_result = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(locale="ja-JP")

        # 1. トップページを開いて本日開催の出走表リンクを探索
        print("[DEBUG] Opening https://autorace.jp/ ...")
        page.goto("https://autorace.jp/", wait_until="networkidle", timeout=30000)
        links = page.eval_on_selector_all("a[href]", "els => els.map(e => e.href)")
        program_links = sorted(set(l for l in links if "Program" in l and today_str in l))
        print(f"[DEBUG] Found {len(program_links)} program links on top page")
        for l in program_links[:5]:
            print(f"[DEBUG] Link: {l}")

        # 開催場ごとのベースURLを特定
        active_tracks = {}
        for l in program_links:
            for tid, tname in TRACKS.items():
                if tid in l.lower():
                    active_tracks[tid] = tname

        # トップから見つからない場合は直接URLで試行
        if not active_tracks:
            active_tracks = TRACKS

        for track_id, track_name in active_tracks.items():
            first_url = f"https://autorace.jp/race_info/Program/{track_id}/{today_str}_1"
            print(f"[DEBUG] Checking {track_name}: {first_url}")
            try:
                page.goto(first_url, wait_until="networkidle", timeout=20000)
                html = page.content()
                r1 = parse_race_page(html, track_id, track_name, 1)
                if not r1:
                    print(f"[DEBUG] {track_name} 1R: no racer data found (page title: {page.title()})")
                    continue

                races_result.append(r1)
                print(f"[DEBUG] {track_name} 1R: OK ({len(r1['racers'])} racers)")

                for race_num in range(2, 13):
                    url = f"https://autorace.jp/race_info/Program/{track_id}/{today_str}_{race_num}"
                    page.goto(url, wait_until="networkidle", timeout=20000)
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
