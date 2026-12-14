import json
import re
from datetime import datetime, timezone, timedelta
from urllib.parse import urljoin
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

def extract_point_from_profile_html(html):
    """選手プロフィールページのHTMLから審査ポイントを抽出"""
    soup = BeautifulSoup(html, "html.parser")
    text = soup.get_text(" ", strip=True)
    # 「審査ポイント」の直後にある小数点3桁（例: 138.192）または数値
    m = re.search(r'審査ポイント[^\d]{0,15}(\d{2,3}\.\d{3})', text)
    if m:
        return float(m.group(1))
    # 現行ランク付近の小数点3桁
    m2 = re.search(r'[SAB]-\d{1,3}[^\d]{0,20}(\d{2,3}\.\d{3})', text)
    if m2:
        return float(m2.group(1))
    return None

def parse_race_skeleton(html, track_id, track_name, race_num):
    """出走表から選手名・車番・ランク・選手プロフィールURLを抽出"""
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

        if not cells[0].isdigit() or not (1 <= int(cells[0]) <= 8):
            continue
        car_no = int(cells[0])
        if car_no in seen_cars:
            continue

        # 選手プロフィールへのリンクを取得
        profile_url = None
        for a in tr.find_all("a", href=True):
            href = a["href"]
            if "Profile" in href or "Player" in href or "racer" in href.lower():
                profile_url = urljoin("https://autorace.jp/", href)
                break
        if not profile_url:
            a_tag = tr.find("a", href=True)
            if a_tag:
                profile_url = urljoin("https://autorace.jp/", a_tag["href"])

        seen_cars.add(car_no)
        racers.append({
            "car": car_no,
            "name": cells[1],
            "lg": track_name,
            "rank": rm.group(1),
            "profileUrl": profile_url,
            "point": None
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
    raw_races = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(locale="ja-JP")

        # 1. トップページから本日開催の場を特定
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

        # 2. 各場の1R〜12Rの出走表を取得
        for track_id, track_name in active_tracks.items():
            for race_num in range(1, 13):
                url = f"https://autorace.jp/race_info/Program/{track_id}/{today_str}_{race_num}"
                try:
                    page.goto(url, wait_until="networkidle", timeout=20000)
                    page.wait_for_timeout(800)
                    r = parse_race_skeleton(page.content(), track_id, track_name, race_num)
                    if not r:
                        break
                    raw_races.append(r)
                except Exception as e:
                    print(f"[DEBUG] Error on {track_name} {race_num}R: {e}")
                    break

        print(f"[DEBUG] Parsed {len(raw_races)} race skeletons")

        # 3. 登場する全選手のプロフィールURLを収集し、審査ポイントを取得
        profile_urls = sorted(set(
            racer["profileUrl"]
            for race in raw_races
            for racer in race["racers"]
            if racer.get("profileUrl")
        ))
        print(f"[DEBUG] Unique player profile URLs: {len(profile_urls)}")

        url_to_point = {}
        if profile_urls:
            # 最初の1人をテスト取得し、fetchで高速取得できるか確認
            test_url = profile_urls[0]
            print(f"[DEBUG] Testing profile URL: {test_url}")
            page.goto(test_url, wait_until="networkidle", timeout=20000)
            page.wait_for_timeout(800)
            test_html = page.content()
            test_pt = extract_point_from_profile_html(test_html)
            print(f"[DEBUG] Test profile point: {test_pt}")

            if test_pt is None:
                # 見つからなかった場合、プロフィール内のキーワード周辺をデバッグ出力
                txt = BeautifulSoup(test_html, "html.parser").get_text(" ", strip=True)
                idx = txt.find("ポイント")
                if idx != -1:
                    print(f"[DEBUG] Profile around 'ポイント': {txt[max(0, idx-30):idx+80]}")
                else:
                    print(f"[DEBUG] Profile sample text: {txt[:300]}")
            else:
                url_to_point[test_url] = test_pt
                # 同一ドメイン内からブラウザのfetchで残りの選手を高速取得
                remaining = profile_urls[1:]
                # 10件ずつ並列取得
                for i in range(0, len(remaining), 10):
                    batch = remaining[i:i+10]
                    html_list = page.evaluate("""async (urls) => {
                        return await Promise.all(urls.map(async (u) => {
                            try {
                                const res = await fetch(u);
                                return await res.text();
                            } catch (e) {
                                return "";
                            }
                        }));
                    }""", batch)
                    for u, h in zip(batch, html_list):
                        pt = extract_point_from_profile_html(h)
                        if pt is not None:
                            url_to_point[u] = pt

                print(f"[DEBUG] Fetched points for {len(url_to_point)} / {len(profile_urls)} players")

        browser.close()

    # 4. レースデータに審査ポイントを紐づけて完成させる
    races_result = []
    for race in raw_races:
        valid_racers = []
        for racer in race["racers"]:
            pt = url_to_point.get(racer.get("profileUrl"))
            if pt is not None:
                valid_racers.append({
                    "car": racer["car"],
                    "name": racer["name"],
                    "lg": racer["lg"],
                    "rank": racer["rank"],
                    "point": pt
                })
        if len(valid_racers) >= 2:
            races_result.append({
                "id": race["id"],
                "track": race["track"],
                "raceNumber": race["raceNumber"],
                "raceTitle": race["raceTitle"],
                "timeBand": race["timeBand"],
                "startTime": race["startTime"],
                "racers": valid_racers
            })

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
