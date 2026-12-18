import asyncio
import json
import re
from datetime import datetime, timezone, timedelta
from urllib.parse import urljoin
from bs4 import BeautifulSoup
from playwright.async_api import async_playwright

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
    """選手プロフィールページのHTMLから審査ポイントを抽出（若手・0点・表記ゆれ対応）"""
    soup = BeautifulSoup(html, "html.parser")
    text = soup.get_text(" ", strip=True)

    # 1. 「審査ポイント」の後ろにある数値（小数点1〜3桁）
    m = re.search(r'審査ポイント[^\d\-－―]{0,30}(\d{1,3}\.\d{1,3})', text)
    if m:
        return float(m.group(1))

    # 2. 現行ランク付近の数値（小数点3桁）
    m2 = re.search(r'[SAB]-\d{1,3}[^\d]{0,40}(\d{1,3}\.\d{3})', text)
    if m2:
        return float(m2.group(1))

    # 3. 新人等で「審査ポイント -」や「審査ポイント 0」表記の場合
    if re.search(r'審査ポイント\s*([-－―]|0(?:\.0+)?(?:\D|$))', text):
        return 0.0

    # 4. 「審査ポイント」の項目自体がなく、2級車・新人等の場合
    if "審査ポイント" not in text and ("2級" in text or "新" in text):
        return 0.0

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

        car_m = re.match(r'^([1-8])$', cells[0].strip())
        if not car_m:
            continue
        car_no = int(car_m.group(1))
        if car_no in seen_cars:
            continue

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

async def block_heavy_resources(route):
    if route.request.resource_type in ("image", "stylesheet", "font", "media"):
        await route.abort()
    else:
        await route.continue_()

async def fetch_single_race(page, track_id, track_name, race_num):
    """1レース分の出走表を取得（最大2回リトライ）"""
    url = f"https://autorace.jp/race_info/Program/{track_id}/{today_str}_{race_num}"
    for attempt in range(2):
        try:
            await page.goto(url, wait_until="networkidle", timeout=25000)
            await page.wait_for_timeout(700)
            r = parse_race_skeleton(await page.content(), track_id, track_name, race_num)
            if r:
                return r
        except Exception as e:
            print(f"[DEBUG] Retry {attempt+1} on {track_name} {race_num}R: {e}")
            await page.wait_for_timeout(1000)
    return None

async def fetch_profile_worker(context, queue, url_to_point, failed_urls, failed_samples):
    page = await context.new_page()
    await page.route("**/*", block_heavy_resources)
    while not queue.empty():
        try:
            url = queue.get_nowait()
        except asyncio.QueueEmpty:
            break

        pt = None
        last_html = ""
        for attempt in range(3):
            try:
                await page.goto(url, wait_until="networkidle", timeout=25000)
                last_html = await page.content()
                pt = extract_point_from_profile_html(last_html)
                if pt is None:
                    await page.wait_for_timeout(1200)
                    last_html = await page.content()
                    pt = extract_point_from_profile_html(last_html)
                if pt is not None:
                    break
            except Exception:
                await page.wait_for_timeout(1000)

        if pt is not None:
            url_to_point[url] = pt
        else:
            failed_urls.append(url)
            if len(failed_samples) == 0 and last_html:
                txt = BeautifulSoup(last_html, "html.parser").get_text(" ", strip=True)
                idx = txt.find("審査")
                snippet = txt[max(0, idx-20):idx+80] if idx != -1 else txt[:150]
                failed_samples.append(f"{url} -> {snippet}")
        queue.task_done()
    await page.close()

async def fetch_with_playwright():
    raw_races = []
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(locale="ja-JP")
        page = await context.new_page()
        await page.route("**/*", block_heavy_resources)

        # 全5場を直接チェック
        for track_id, track_name in TRACKS.items():
            print(f"[DEBUG] Checking {track_name} 1R...")
            r1 = await fetch_single_race(page, track_id, track_name, 1)
            if not r1:
                print(f"[DEBUG] {track_name}: no race today")
                continue

            track_count = 1
            raw_races.append(r1)
            consecutive_misses = 0

            for race_num in range(2, 13):
                r = await fetch_single_race(page, track_id, track_name, race_num)
                if r:
                    raw_races.append(r)
                    track_count += 1
                    consecutive_misses = 0
                else:
                    consecutive_misses += 1
                    print(f"[DEBUG] {track_name} {race_num}R: not found (miss {consecutive_misses}/2)")
                    if consecutive_misses >= 2:
                        break

            print(f"[DEBUG] {track_name}: collected {track_count} races")

        await page.close()
        print(f"[DEBUG] Total parsed race skeletons: {len(raw_races)}")

        profile_urls = sorted(set(
            racer["profileUrl"]
            for race in raw_races
            for racer in race["racers"]
            if racer.get("profileUrl")
        ))
        print(f"[DEBUG] Unique player profile URLs: {len(profile_urls)}")

        url_to_point = {}
        failed_urls = []
        failed_samples = []
        if profile_urls:
            queue = asyncio.Queue()
            for u in profile_urls:
                queue.put_nowait(u)

            workers = [
                asyncio.create_task(fetch_profile_worker(context, queue, url_to_point, failed_urls, failed_samples))
                for _ in range(3)
            ]
            await asyncio.gather(*workers)
            print(f"[DEBUG] Fetched points for {len(url_to_point)} / {len(profile_urls)} players")
            if failed_urls:
                print(f"[DEBUG] Failed URLs ({len(failed_urls)}): {failed_urls[:5]}")
            if failed_samples:
                print(f"[DEBUG] Failed sample: {failed_samples[0]}")

        await browser.close()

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
    asyncio.run(fetch_with_playwright())
