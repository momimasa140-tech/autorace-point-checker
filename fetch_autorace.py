import json
import re
import time
from datetime import datetime, timezone, timedelta
import requests
from bs4 import BeautifulSoup

JST = timezone(timedelta(hours=+9), 'JST')
now_jst = datetime.now(JST)
today_str = now_jst.strftime('%Y-%m-%d')
target_date_compact = now_jst.strftime('%Y%m%d')

# オートレース場名とIDの対応
TRACK_NAME_TO_ID = {
    "川口": "kawaguchi",
    "伊勢崎": "isesaki",
    "浜松": "hamamatsu",
    "飯塚": "iizuka",
    "山陽": "sanyo",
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

def fetch_races():
    races_result = []
    session = requests.Session()
    session.headers.update(HEADERS)

    # 1. オッズパークのオートレーストップから当日の出走表リンクを探索
    top_url = "https://www.oddspark.com/autorace/"
    print(f"[DEBUG] Fetching top page: {top_url}")
    try:
        res = session.get(top_url, timeout=15)
        print(f"[DEBUG] Top page status: {res.status_code}, length: {len(res.text)}")
        res.encoding = res.apparent_encoding
        soup = BeautifulSoup(res.text, "html.parser")

        # 当日日付を含む出走表リンクを収集
        race_links = set()
        for a in soup.find_all("a", href=True):
            href = a["href"]
            if "RaceList.do" in href or "OneDayRaceList.do" in href:
                if target_date_compact in href:
                    full_url = href if href.startswith("http") else f"https://www.oddspark.com{href}"
                    race_links.add(full_url)

        print(f"[DEBUG] Found {len(race_links)} links for {target_date_compact}")
        for l in list(race_links)[:5]:
            print(f"[DEBUG] Sample link: {l}")

        # リンクが見つからない場合は直接URLパターンを試行
        if not race_links:
            for code in ["01", "02", "03", "04", "05"]:
                race_links.add(f"https://www.oddspark.com/autorace/OneDayRaceList.do?raceDy={target_date_compact}&placeCd={code}")

        for url in sorted(race_links):
            print(f"[DEBUG] Checking: {url}")
            r_res = session.get(url, timeout=15)
            r_res.encoding = r_res.apparent_encoding
            print(f"[DEBUG] -> status: {r_res.status_code}, title: {BeautifulSoup(r_res.text, 'html.parser').title.string if BeautifulSoup(r_res.text, 'html.parser').title else 'None'}")

            if r_res.status_code != 200:
                continue

            r_soup = BeautifulSoup(r_res.text, "html.parser")
            page_text = r_soup.get_text(" ", strip=True)

            # 開催場の特定
            track_name = "不明"
            for name in TRACK_NAME_TO_ID:
                if name in page_text[:500]:
                    track_name = name
                    break
            track_id = TRACK_NAME_TO_ID.get(track_name, "other")

            tables = r_soup.find_all("table")
            race_counter = 0
            for tbl in tables:
                tbl_text = tbl.get_text(" ", strip=True)
                # ランク(S-1, A-120, B-50等)と小数点3桁の審査ポイントを含むテーブルを抽出
                if not re.search(r'[SAB]-\d{1,3}', tbl_text):
                    continue

                race_counter += 1
                prev_el = tbl.find_previous(["h2", "h3", "h4", "div", "p"])
                prev_text = prev_el.get_text(" ", strip=True) if prev_el else ""

                r_match = re.search(r'(\d{1,2})\s*R', prev_text)
                race_num = int(r_match.group(1)) if r_match else race_counter

                t_match = re.search(r'(\d{1,2}:\d{2})', prev_text)
                start_time = t_match.group(1) if t_match else "15:00"

                title_match = re.search(r'(予選|一般戦|選抜戦|準決勝戦|優勝戦|特別予選|オープン戦)', prev_text)
                race_title = title_match.group(1) if title_match else "予選"

                racers = []
                for tr in tbl.find_all("tr"):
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
                        if rank in c or re.search(r'[一-龥ぁ-んァ-ヶ]{2,5}\s*[一-龥ぁ-んァ-ヶ]{1,5}', c):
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
            time.sleep(1)
    except Exception as e:
        print(f"[DEBUG] Exception occurred: {e}")

    output = {
        "date": today_str,
        "updatedAt": now_jst.strftime('%Y-%m-%d %H:%M:%S JST'),
        "races": races_result
    }
    with open("data.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    print(f"[DEBUG] Finished. Saved {len(races_result)} races.")

if __name__ == "__main__":
    fetch_races()
