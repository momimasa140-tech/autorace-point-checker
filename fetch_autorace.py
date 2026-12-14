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

def extract_racers_from_json(data):
    """JSONデータ内から選手リスト（車番・選手名・ランク・審査ポイント）を再帰的に探索"""
    found = []
    if isinstance(data, list):
        # 選手オブジェクトの配列かどうか判定
        temp = []
        for idx, item in enumerate(data):
            if not isinstance(item, dict):
                continue
            item_str = json.dumps(item, ensure_ascii=False)
            rank_m = re.search(r'([SAB]-?\d{1,3})', item_str)
            pt_m = re.search(r'(\d{2,3}\.\d{3})', item_str)
            if rank_m and pt_m:
                # 名前・車番をキー名から推測
                name = None
                car = idx + 1
                for k, v in item.items():
                    kl = k.lower()
                    if isinstance(v, str) and ("name" in kl or "racer" in kl) and re.search(r'[一-龥ぁ-んァ-ヶ]', v):
                        name = v.strip()
                    if ("car" in kl or "no" in kl or "frame" in kl) and str(v).isdigit() and 1 <= int(v) <= 8:
                        car = int(v)
                temp.append({
                    "car": car,
                    "name": name or f"{car}号車選手",
                    "rank": rank_m.group(1),
                    "point": float(pt_m.group(1))
                })
        if len(temp) >= 2:
            return temp
        for item in data:
            res = extract_racers_from_json(item)
            if res:
                return res
    elif isinstance(data, dict):
        for v in data.values():
            res = extract_racers_from_json(v)
            if res:
                return res
    return found

def fetch_with_playwright():
    races_result = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(locale="ja-JP")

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

        for track_id, track_name in active_tracks.items():
            for race_num in range(1, 13):
                url = f"https://autorace.jp/race_info/Program/{track_id}/{today_str}_{race_num}"
                captured_jsons = []

                def handle_response(response):
                    try:
                        ct = response.headers.get("content-type", "")
                        if "json" in ct.lower() and "autorace.jp" in response.url:
                            captured_jsons.append((response.url, response.json()))
                    except Exception:
                        pass

                page.on("response", handle_response)
                try:
                    page.goto(url, wait_until="networkidle", timeout=20000)
                    page.wait_for_timeout(1200)
                finally:
                    page.remove_listener("response", handle_response)

                racers = []
                for api_url, jdata in captured_jsons:
                    racers = extract_racers_from_json(jdata)
                    if racers:
                        break

                html = page.content()
                soup = BeautifulSoup(html, "html.parser")
                page_text = soup.get_text(" ", strip=True)
                t_match = re.search(r'発走予定時刻[^\d]*(\d{1,2}:\d{2})', page_text) or re.search(r'(\d{1,2}:\d{2})', page_text)
                start_time = t_match.group(1) if t_match else "15:00"
                title_match = re.search(r'(予選|一般戦|選抜戦|準決勝戦|優勝戦|特別予選|オープン戦)', page_text)
                race_title = title_match.group(1) if title_match else "予選"

                if racers:
                    for r in racers:
                        r["lg"] = track_name
                    races_result.append({
                        "id": f"{track_id}_{race_num}R",
                        "track": track_name,
                        "raceNumber": race_num,
                        "raceTitle": race_title,
                        "timeBand": judge_time_band(start_time),
                        "startTime": start_time,
                        "racers": racers
                    })
                    print(f"[DEBUG] {track_name} {race_num}R: OK ({len(racers)} racers)")
                else:
                    if race_num == 1:
                        print(f"[DEBUG] {track_name} 1R: no data. Captured JSON URLs: {[u for u, _ in captured_jsons[:5]]}")
                        # ランクを含む最初の行の生テキストを1件だけ出力して構造を確認
                        for tr in soup.find_all("tr"):
                            txt = tr.get_text(" | ", strip=True)
                            if re.search(r'[SAB]-\d{1,3}', txt):
                                print(f"[DEBUG] Sample TR: {txt[:200]}")
                                break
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
