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

def fetch_ranking_map(page, ranking_url):
    """公式ランキングページから ランク(S-1等) -> 審査ポイント の辞書を作成"""
    rank_map = {}
    if not ranking_url:
        return rank_map
    try:
        print(f"[DEBUG] Fetching ranking map from: {ranking_url}")
        page.goto(ranking_url, wait_until="networkidle", timeout=30000)
        page.wait_for_timeout(1500)
        soup = BeautifulSoup(page.content(), "html.parser")
        rank_re = re.compile(r'([SAB]-\d{1,3})')
        pt_re = re.compile(r'(?<!\d)(\d{2,3}\.\d{3})(?!\d)')

        for tr in soup.find_all("tr"):
            txt = tr.get_text(" ", strip=True)
            rm = rank_re.search(txt)
            pm = pt_re.search(txt)
            if rm and pm:
                rank_map[rm.group(1)] = float(pm.group(1))
        print(f"[DEBUG] Loaded {len(rank_map)} racers from ranking page")
    except Exception as e:
        print(f"[DEBUG] Ranking fetch error: {e}")
    return rank_map

def parse_race_page(html, track_id, track_name, race_num, rank_map):
    soup = BeautifulSoup(html, "html.parser")
    page_text = soup.get_text(" ", strip=True)

    t_match = re.search(r'発走予定時刻[^\d]*(\d{1,2}:\d{2})', page_text) or re.search(r'(\d{1,2}:\d{2})', page_text)
    start_time = t_match.group(1) if t_match else "15:00"

    title_match = re.search(r'(予選|一般戦|選抜戦|準決勝戦|優勝戦|特別予選|オープン戦)', page_text)
    race_title = title_match.group(1) if title_match else "予選"

    racers = []
    seen_cars = set()

    # 日本語と隣接していてもマッチするように \b を外した正規表現
    rank_re = re.compile(r'([SAB]-\d{1,3})')
    pt_re = re.compile(r'(?<!\d)(\d{2,3}\.\d{3})(?!\d)')

    for tr in soup.find_all("tr"):
        txt = tr.get_text(" ", strip=True)
        if len(txt) < 8 or len(txt) > 500:
            continue

        rm = rank_re.search(txt)
        if not rm:
            continue
        rank = rm.group(1)

        # 審査ポイント：行内から取得できればそれを使い、なければランキング表から補完
        pm = pt_re.search(txt)
        if pm:
            point = float(pm.group(1))
        elif rank in rank_map:
            point = rank_map[rank]
        else:
            continue

        # 車番の抽出
        car_m = re.match(r'^([1-8])\D', txt)
        car_no = int(car_m.group(1)) if car_m else (len(racers) + 1)
        if car_no in seen_cars or car_no > 8:
            continue

        # 選手名の抽出
        name = f"{car_no}号車選手"
        for nc in re.findall(r'[一-龥々ヶ]{1,4}[\s ]*[一-龥ぁ-んァ-ヶ々]{1,4}', txt):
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
    return None

def fetch_with_playwright():
    races_result = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(locale="ja-JP")

        print("[DEBUG] Opening https://autorace.jp/ ...")
        page.goto("https://autorace.jp/", wait_until="networkidle", timeout=30000)
        links = page.eval_on_selector_all("a[href]", "els => els.map(e => ({text: e.innerText.trim(), href: e.href}))")

        # ランキングページのURLを探す
        ranking_url = None
        for l in links:
            if "ランキング" in l["text"] or "ranking" in l["href"].lower():
                ranking_url = l["href"]
                break

        program_links = sorted(set(l["href"] for l in links if "Program" in l["href"] and today_str in l["href"]))
        print(f"[DEBUG] Found {len(program_links)} program links")

        # ランキング表から審査ポイント辞書を取得
        rank_map = fetch_ranking_map(page, ranking_url)

        active_tracks = {}
        for l in program_links:
            for tid, tname in TRACKS.items():
                if tid in l.lower():
                    active_tracks[tid] = tname

        if not active_tracks:
            active_tracks = TRACKS

        for track_id, track_name in active_tracks.items():
            for race_num in range(1, 13):
                url = f"https://autorace.jp/race_info/Program/{track_id}/{today_str}_{race_num}"
                try:
                    page.goto(url, wait_until="networkidle", timeout=20000)
                    page.wait_for_timeout(1200)
                    r = parse_race_page(page.content(), track_id, track_name, race_num, rank_map)
                    if not r:
                        if race_num == 1:
                            print(f"[DEBUG] {track_name} 1R: no data")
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
