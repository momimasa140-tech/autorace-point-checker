import json
import re
import time
from datetime import datetime, timezone, timedelta
import requests
from bs4 import BeautifulSoup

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

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept-Language": "ja,en-US;q=0.9,en;q=0.8",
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

def fetch_autorace_official():
    races_result = []
    session = requests.Session()
    session.headers.update(HEADERS)

    # 1. 公式サイトトップから本日開催の場・出走表リンクを確認
    top_url = "https://autorace.jp/"
    print(f"[DEBUG] Fetching official top: {top_url}")
    try:
        top_res = session.get(top_url, timeout=15)
        print(f"[DEBUG] Top status: {top_res.status_code}, length: {len(top_res.text)}")
        if top_res.status_code != 200:
            raise Exception(f"Top page returned {top_res.status_code}")

        # 各場の1R〜12Rの出走表ページを確認
        for track_id, track_name in TRACKS.items():
            # まず1Rが存在するか確認して開催有無を判定
            first_url = f"https://autorace.jp/race_info/Program/{track_id}/{today_str}_1"
            r1 = session.get(first_url, timeout=15)
            if r1.status_code != 200 or not re.search(r'[SAB]-\d{1,3}', r1.text):
                print(f"[DEBUG] {track_name}: no race today (status={r1.status_code})")
                continue

            print(f"[DEBUG] {track_name}: race found! Fetching 1R-12R...")
            for race_num in range(1, 13):
                url = first_url if race_num == 1 else f"https://autorace.jp/race_info/Program/{track_id}/{today_str}_{race_num}"
                res = r1 if race_num == 1 else session.get(url, timeout=15)
                if res.status_code != 200:
                    break

                soup = BeautifulSoup(res.text, "html.parser")
                page_text = soup.get_text(" ", strip=True)

                # 発走時刻
                t_match = re.search(r'発走予定時刻[^\d]*(\d{1,2}:\d{2})', page_text) or re.search(r'(\d{1,2}:\d{2})', page_text)
                start_time = t_match.group(1) if t_match else "15:00"

                # レース名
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
                    races_result.append({
                        "id": f"{track_id}_{race_num}R",
                        "track": track_name,
                        "raceNumber": race_num,
                        "raceTitle": race_title,
                        "timeBand": judge_time_band(start_time),
                        "startTime": start_time,
                        "racers": racers
                    })
                time.sleep(0.5)
    except Exception as e:
        print(f"[DEBUG] Exception: {e}")

    output = {
        "date": today_str,
        "updatedAt": now_jst.strftime('%Y-%m-%d %H:%M:%S JST'),
        "races": races_result
    }
    with open("data.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    print(f"[DEBUG] Finished. Saved {len(races_result)} races.")

if __name__ == "__main__":
    fetch_autorace_official()
