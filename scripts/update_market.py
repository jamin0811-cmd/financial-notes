"""Publish daily, unadjusted KRX prices from the FSC public data API."""
import argparse
import json
import os
import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlencode
from urllib.request import urlopen
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "market-days"
API = "https://apis.data.go.kr/1160100/GetStockSecuritiesInfoService_V3/getStockPriceInfo"
HISTORY_DAYS = 280
PAGE_SIZE = 1000
CODE = re.compile(r"[A-Z0-9]{6}")


def korea_today():
    return datetime.now(ZoneInfo("Asia/Seoul")).date()


def write_json(path, payload):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    temporary.replace(path)


def request_page(key, day, page):
    query = urlencode(dict(serviceKey=key, basDt=day.strftime("%Y%m%d"), pageNo=page,
                           numOfRows=PAGE_SIZE, resultType="json"))
    for attempt in range(3):
        try:
            with urlopen(API + "?" + query, timeout=25) as response:
                return json.load(response)
        except HTTPError as error:
            if error.code not in {429, 500, 502, 503, 504} or attempt == 2:
                raise RuntimeError(f"Stock API HTTP {error.code}; check the key and quota.") from None
        except (URLError, TimeoutError):
            if attempt == 2:
                raise RuntimeError("Stock API request timed out.") from None
        except ValueError:
            raise RuntimeError("Stock API did not return JSON; check the service key.") from None
        sleep(2 ** attempt)


def normalized(item):
    code = str(item["srtnCd"]).strip().upper()
    if not CODE.fullmatch(code):
        return None
    opn, high, low, close, volume = (int(item[k]) for k in ("mkp", "hipr", "lopr", "clpr", "trqu"))
    if not (0 < low <= min(opn, close) <= max(opn, close) <= high and volume >= 0):
        return None
    return [code, item["itmsNm"], item["mrktCtg"], opn, high, low, close, volume]


def collect_day(key, day):
    rows, page, received = {}, 1, 0
    while True:
        document = request_page(key, day, page)
        result = document.get("response") or {}
        status = str(result.get("header", {}).get("resultCode", "unknown"))
        if status not in {"00", "0"}:
            raise RuntimeError(f"Stock API rejected a request (code {status[:12]}). Check the key and quota.")
        body = result["body"]
        total = int(body["totalCount"])
        items = (body.get("items") or {}).get("item") or []
        if isinstance(items, dict):
            items = [items]
        for item in items:
            if item["basDt"] != day.strftime("%Y%m%d"):
                raise RuntimeError("Stock API returned a different trading date.")
            row = normalized(item)
            if row:
                rows[row[0]] = row
        received += len(items)
        if received >= total:
            return day, sorted(rows.values())
        if not items or page >= 20:
            raise RuntimeError("Stock API pagination did not return a complete trading day.")
        page += 1


def collect():
    raw_key = os.environ.get("FSC_STOCK_API_KEY", "").strip()
    if not raw_key:
        print("Stock API key is missing. Keeping previously published market data.")
        return
    key = unquote(raw_key)
    ARCHIVE.mkdir(exist_ok=True)
    today = korea_today()
    days = [today - timedelta(days=offset) for offset in range(1, HISTORY_DAYS + 1)]
    days = [day for day in days if day.weekday() < 5 and
            (not (ARCHIVE / f"{day}.json").exists() or day >= today - timedelta(days=7))]
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda day: collect_day(key, day), days))
    count = 0
    for day, rows in results:
        path = ARCHIVE / f"{day}.json"
        if rows or (not path.exists() and day < today - timedelta(days=14)):
            write_json(path, rows)
            count += bool(rows)
    if not count and not any(path.stat().st_size > 3 for path in ARCHIVE.glob("*.json")):
        raise RuntimeError("The stock API returned no valid trading prices.")
    print(f"Collected {count} trading days with valid stock prices.")


def build(destination):
    start = korea_today() - timedelta(days=HISTORY_DAYS)
    series, instruments = defaultdict(list), {}
    latest = ""
    for path in sorted(ARCHIVE.glob("*.json")):
        if path.stem < str(start):
            continue
        rows = json.loads(path.read_text(encoding="utf-8"))
        if not rows:
            continue
        latest = path.stem
        for code, name, market, *prices in rows:
            if CODE.fullmatch(code):
                series[code].append([path.stem, *prices])
                instruments[code] = dict(code=code, name=name, market=market)
    if not latest:
        print("No collected stock data available to publish.")
        return
    destination.mkdir(parents=True, exist_ok=True)
    for code, rows in series.items():
        write_json(destination / f"{code}.json", rows)
    symbols = sorted(instruments.values(), key=lambda item: (item["name"], item["code"]))
    write_json(destination / "index.json", dict(date=latest, symbols=symbols))
    print(f"Prepared {len(symbols)} stock charts through {latest}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("collect")
    commands.add_parser("build").add_argument("destination", type=Path)
    args = parser.parse_args()
    if args.command == "collect":
        collect()
    else:
        build(args.destination)
