"""Collect public notice metadata and retain previously seen posts."""
import html
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen

SOURCE = "https://www.fsc.go.kr/po040200"
OUTPUT = Path(__file__).resolve().parents[1] / "issues.json"
ANCHOR = re.compile(
    r'<a\b[^>]*?\bhref\s*=\s*["\'](?:https://www\.fsc\.go\.kr)?'
    r'/po040200/(\d+)(?:\?[^"\']*)?["\'][^>]*>(.*?)</a\s*>',
    re.I | re.S,
)

def clean(markup):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", markup)).split())

def collect(page):
    anchors = list(ANCHOR.finditer(page))
    posts = {}
    for index, match in enumerate(anchors):
        identifier, markup = match.groups()
        title = clean(markup)
        following = anchors[index + 1].start() if index + 1 < len(anchors) else len(page)
        metadata = clean(page[match.end():following])
        date = re.search(r"\b20\d{2}-\d{2}-\d{2}\b", metadata)
        department = re.search(r"담당부서\s*[:：]\s*(.*?)\s*(?:조회수|$)", metadata)
        if not title or not date:
            continue
        if "입법예고" in title or "규정변경예고" in title:
            category = "기타"
        elif "훈령" in title:
            category = "훈령"
        elif "고시" in title:
            category = "고시"
        elif "공고" in title or re.search(r"금융투자업.*(?:등록|승인)", title):
            category = "공고"
        else:
            category = "기타"
        posts[identifier] = dict(id=identifier, title=title, date=date.group(), type=category,
                                 url=f"{SOURCE}/{identifier}", department=department[1].strip() if department else "")
    return posts

def main():
    request = Request(SOURCE, headers={"User-Agent": "FinancialNotes/1.0 (daily public notices)"})
    with urlopen(request, timeout=25) as response:
        page = response.read().decode(response.headers.get_content_charset() or "utf-8")
    posts = collect(page)
    if not posts:
        raise RuntimeError("No notices parsed. Check the FSC board markup.")
    previous = json.loads(OUTPUT.read_text(encoding="utf-8")) if OUTPUT.exists() else {"items": []}
    combined = {str(item["id"]): item for item in previous["items"]}
    combined.update(posts)
    items = sorted(combined.values(), key=lambda item: (item["date"], int(item["id"])), reverse=True)
    result = dict(checkedAt=datetime.now(timezone.utc).isoformat(), items=items)
    temporary = OUTPUT.with_suffix(".tmp")
    temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(OUTPUT)

if __name__ == "__main__":
    main()
