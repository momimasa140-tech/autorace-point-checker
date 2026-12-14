import json
import re
import time
from datetime import datetime, timezone, timedelta
import requests
from bs4 import BeautifulSoup

# 日本時間 (JST) の取得
JST = timezone(timedelta(hours=+9), 'JST')
now_jst = datetime.now(JST)
today_str = now_jst.strftime('%Y-%m-%d')
target_date_compact = now_jst.strftime('%Y%m%d')

# オートレース場コード一覧
TRACKS = {
    "01": {"name": "川口", "id": "kawaguchi"},
    "02": {"name": "伊勢崎", "id": "isesaki"},
    "03": {"name": "浜松", "id": "hamamatsu"},
    "04": {"name": "飯塚", "id": "iizuka"},
    "05": {"name": "山陽", "id": "sanyo"},
}

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
}

def judge_time_band(start_time_str):
    """発走時刻から開催時間帯（モーニング/デイ/ナイター/ミッドナイト）を判定"""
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

def fetch_oddspark_day():
    """オッズパークの当日開催ページから全場・全レースの出走表と審査ポイントを収集"""
    races_result = []
    session = requests.Session()
    session.headers.update(HEADERS)

    for track_code, info in TRACKS.items():
        # オッズパーク 1日出走表URL（開催がない日は404または該当なしになる）
        url = f"https://www.oddspark.com/autorace/OneDayRaceList.do?raceDy={target_date_compact}&placeCd={track_code}"
        try:
            res = session.get(url, timeout=15)
            res.encoding = res.apparent_encoding
            if res.status_code != 200 or "出走表" not in res.text:
                continue

            soup = BeautifulSoup(res.text, "html.parser")
            # レースごとのブロック・テーブルを解析
            race_blocks = soup.select(".race-list-block, table.race-table, .program-table")
            
            # テキストベース・テーブルベース双方に対応した柔軟な抽出
            tables = soup.find_all("table")
            race_no_counter = 0

            for tbl in tables:
                tbl_text = tbl.get_text(" ", strip=True)
                # 審査ポイント（例: 138.192 や 85.410 など小数点以下3桁の数値）とランク(S-1, A-120, B-50等)を含むテーブルを対象
                if not re.search(r'[SAB]-\d{1,3}', tbl_text):
                    continue

                race_no_counter += 1
                # 直前の見出し等からレース番号と発走時刻を取得
                prev_text = ""
                prev_el = tbl.find_previous(["h2", "h3", "h4", "div", "p"])
                if prev_el:
                    prev_text = prev_el.get_text(" ", strip=True)

                r_match = re.search(r'(\d{1,2})\s*R', prev_text)
                race_num = int(r_match.group(1)) if r_match else race_no_counter

                t_match = re.search(r'(\d{1,2}:\d{2})', prev_text)
                start_time = t_match.group(1) if t_match else ("20:40" if race_num >= 8 else "15:00")

                # レースタイトル（予選・準決勝戦・優勝戦など）
                title_match = re.search(r'(予選|一般戦|選抜戦|準決勝戦|優勝戦|特別予選|オープン戦)', prev_text)
                race_title = title_match.group(1) if title_match else "予選"

                racers = []
                rows = tbl.find_all("tr")
                for tr in rows:
                    row_txt = tr.get_text(" ", strip=True)
                    rank_m = re.search(r'([SAB]-\d{1,3})', row_txt)
                    pt_m = re.search(r'(\d{2,3}\.\d{3})', row_txt)
                    if not (rank_m and pt_m):
                        continue

                    rank = rank_m.group(1)
                    point = float(pt_m.group(1))

                    # 車番抽出（先頭の1〜8の数字）
                    car_m = re.match(r'^([1-8])\b', row_txt)
                    car_no = int(car_m.group(1)) if car_m else (len(racers) + 1)

                    # 選手名抽出（ランクの前にある日本語氏名）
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
                        "lg": info["name"],
                        "rank": rank,
                        "point": point
                    })

                if len(racers) >= 2:
                    races_result.append({
                        "id": f"{info['id']}_{race_num}R",
                        "track": info["name"],
                        "raceNumber": race_num,
                        "raceTitle": race_title,
                        "timeBand": judge_time_band(start_time),
                        "startTime": start_time,
                        "racers": racers
                    })
            time.sleep(1)
        except Exception as e:
            print(f"Error fetching {info['name']}: {e}")

    output = {
        "date": today_str,
        "updatedAt": now_jst.strftime('%Y-%m-%d %H:%M:%S JST'),
        "races": races_result
    }

    with open("data.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    print(f"Saved {len(races_result)} races to data.json")

if __name__ == "__main__":
    fetch_oddspark_day()
