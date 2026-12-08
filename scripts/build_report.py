#!/usr/bin/env python3
"""
Bản tin Tài chính – Vàng – Kinh tế: thu thập, tổng hợp và xuất dữ liệu cho trang tĩnh.

Mỗi sáng (GitHub Actions, 08:00 giờ Việt Nam) script này:
  1. Đọc RSS chuyên mục kinh tế của các báo chính thống (config/sources.json).
  2. Giữ tin trong 24 giờ qua, gom các tin cùng sự kiện, chấm điểm mức liên quan.
  3. Lấy trích đoạn nội dung của khoảng 36 tin ứng viên.
  4. Lấy số liệu thị trường: giá vàng SJC, vàng thế giới, tỷ giá Vietcombank.
  5. Gọi LLM MỘT lần để chọn top 10 và tóm tắt (system prompt: prompts/system_prompt.md).
  6. Ghi data/archive/YYYY-MM-DD.json, data/latest.json, data/index.json.

Chỉ dùng thư viện chuẩn của Python 3.10+, không cần pip install.

Biến môi trường:
  LLM_API_KEY     khóa API (bắt buộc để có tóm tắt AI; thiếu thì chạy chế độ không AI)
  LLM_BASE_URL    mặc định https://stream-netmind.viettel.vn/aigw/ai/v1
  LLM_MODELS      danh sách model, phân cách bằng dấu phẩy, thử lần lượt
  LLM_MAX_TOKENS  mặc định 24000 (gồm cả token suy luận)
  LLM_THINKING    "1" (mặc định) bật chế độ suy luận của Qwen — chính xác hơn, ~1 phút;
                  "0" tắt — nhanh hơn (~30 giây). Lần thử lại luôn tắt suy luận.
  LLM_TIMEOUT     giây, mặc định 600
"""

from __future__ import annotations

import argparse
import gzip
import html
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
ARCHIVE_DIR = DATA_DIR / "archive"
SOURCES_FILE = ROOT / "config" / "sources.json"
PROMPT_FILE = ROOT / "prompts" / "system_prompt.md"

VN_TZ = timezone(timedelta(hours=7))
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)

DEFAULT_BASE_URL = "https://stream-netmind.viettel.vn/aigw/ai/v1"
DEFAULT_MODELS = "Qwen/Qwen3.5-122B-A10B-FP8,MiniMax/MiniMax-M3"

TOP_N = 10
MAX_CANDIDATES = 36
PER_SOURCE_CAP = 6
# Giới hạn số ứng viên theo chủ đề chính, để tin "giá vàng hôm nay" của nhiều báo
# không chiếm hết chỗ của tin vĩ mô, tiền tệ, chứng khoán.
PER_TOPIC_CAP = {"vang": 7, "tien-te": 9, "chung-khoan": 8, "vi-mo": 10}
EXCERPT_CHARS = 1000
LUONG_PER_OUNCE = 37.5 / 31.1034768  # 1 lượng = 37,5 g; 1 troy ounce = 31,1034768 g

CATEGORIES = [
    "vang", "tien-te", "chung-khoan", "vi-mo",
    "doanh-nghiep", "bat-dong-san", "hang-hoa", "quoc-te",
]

# Từ khóa chấm điểm sơ bộ (trước khi đưa cho LLM). Trọng số theo chủ đề.
TOPIC_KEYWORDS: dict[str, tuple[float, list[str]]] = {
    "vang": (3.0, [
        "giá vàng", "vàng miếng", "vàng nhẫn", "vàng sjc", "sjc", "kim loại quý",
        "vàng thế giới", "ounce", "doji", "pnj", "bảo tín", "vàng",
    ]),
    "tien-te": (2.5, [
        "lãi suất", "tỷ giá", "ngân hàng nhà nước", "nhnn", "tín dụng", "tiền gửi",
        "lãi suất huy động", "lãi suất cho vay", "usd", "đô la", "fed", "chính sách tiền tệ",
        "thanh khoản", "nợ xấu", "ngân hàng", "tiết kiệm", "ngoại tệ",
    ]),
    "chung-khoan": (2.0, [
        "chứng khoán", "vn-index", "vnindex", "cổ phiếu", "trái phiếu", "khối ngoại",
        "hose", "hnx", "upcom", "niêm yết", "cổ tức", "nâng hạng", "thanh khoản thị trường",
    ]),
    "vi-mo": (2.0, [
        "gdp", "cpi", "lạm phát", "tăng trưởng", "xuất khẩu", "nhập khẩu", "fdi",
        "đầu tư công", "ngân sách", "thuế", "vĩ mô", "giải ngân", "bộ tài chính",
        "chính phủ", "thủ tướng", "quốc hội", "nghị định", "nghị quyết", "pmi",
        "thặng dư", "nợ công", "kinh tế",
    ]),
    "hang-hoa": (1.5, [
        "giá dầu", "giá xăng", "xăng dầu", "dầu thô", "giá bạc", "giá đồng", "giá cà phê",
        "giá lúa", "giá thép", "hàng hóa",
    ]),
    "bat-dong-san": (1.0, ["bất động sản", "nhà ở", "chung cư", "giá nhà", "đất nền"]),
    "quoc-te": (1.0, [
        "phố wall", "thuế quan", "ecb", "boj", "trung quốc", "kinh tế mỹ", "kinh tế thế giới",
    ]),
}
NEGATIVE_KEYWORDS = [
    "khuyến mãi", "ưu đãi khách hàng", "ra mắt sản phẩm", "tuyển dụng", "xổ số",
    "trúng thưởng", "tri ân", "giải thưởng", "vinh danh", "lễ khánh thành",
]


# --------------------------------------------------------------------------- tiện ích

def log(msg: str) -> None:
    print(f"[{datetime.now(VN_TZ):%H:%M:%S}] {msg}", file=sys.stderr, flush=True)


def gh_warning(msg: str) -> None:
    """Hiện cảnh báo trên giao diện GitHub Actions (nếu đang chạy ở đó)."""
    if os.environ.get("GITHUB_ACTIONS") == "true":
        print(f"::warning::{msg}", flush=True)


def load_dotenv(path: Path = ROOT / ".env") -> None:
    """Đọc file .env (chỉ dùng khi chạy local; .env đã nằm trong .gitignore)."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def http_get(url: str, *, data: bytes | None = None, headers: dict | None = None,
             timeout: int = 20, retries: int = 1) -> bytes:
    h = {
        "User-Agent": USER_AGENT,
        "Accept": "*/*",
        "Accept-Encoding": "gzip",
        "Accept-Language": "vi-VN,vi;q=0.9,en;q=0.5",
    }
    if headers:
        h.update(headers)
    last_err: Exception | None = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, data=data, headers=h)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
            if raw[:2] == b"\x1f\x8b":
                raw = gzip.decompress(raw)
            return raw
        except urllib.error.HTTPError as e:
            last_err = e
            if 400 <= e.code < 500 and e.code != 429:
                break
        except Exception as e:  # noqa: BLE001 — mạng chập chờn: thử lại
            last_err = e
        time.sleep(1.5 * (attempt + 1))
    assert last_err is not None
    raise last_err


TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")


def clean_text(s: str | None) -> str:
    if not s:
        return ""
    s = html.unescape(s)
    s = TAG_RE.sub(" ", s)
    s = html.unescape(s)  # một số báo mã hóa thực thể HTML hai lần
    s = unicodedata.normalize("NFC", s)
    return WS_RE.sub(" ", s).strip()


def parse_date(s: str | None) -> datetime | None:
    if not s:
        return None
    s = s.strip()
    norm = re.sub(r"([+-]\d{2}):(\d{2})$", r"\1\2", s)  # +07:00 -> +0700
    norm = re.sub(r"([+-]\d{2})$", r"\g<1>00", norm)  # +07 -> +0700
    try:
        dt = parsedate_to_datetime(norm)
        return dt if dt.tzinfo else dt.replace(tzinfo=VN_TZ)
    except (TypeError, ValueError, IndexError):
        pass
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=VN_TZ)
    except ValueError:
        pass
    for fmt in ("%m/%d/%Y %I:%M:%S %p", "%d/%m/%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=VN_TZ)
        except ValueError:
            continue
    return None


def to_iso(s: str | None, fmt: str) -> str | None:
    """Chuyển chuỗi thời gian (giờ Việt Nam) sang ISO 8601; giữ nguyên nếu không đọc được."""
    if not s:
        return None
    try:
        return datetime.strptime(s.strip(), fmt).replace(tzinfo=VN_TZ).isoformat(timespec="minutes")
    except ValueError:
        return s


def fmt_vn(x: float, decimals: int = 0) -> str:
    """Định dạng số kiểu Việt Nam: 1.234,56"""
    s = f"{x:,.{decimals}f}"
    return s.replace(",", "\0").replace(".", ",").replace("\0", ".")


def fmt_trieu(v: float | None) -> str | None:
    """132500000 -> '132,5' (triệu đồng)"""
    if v is None:
        return None
    s = fmt_vn(v / 1e6, 2)
    return s.rstrip("0").rstrip(",")


def signed(s: str, v: float) -> str:
    """Thêm dấu + cho số dương (số âm đã có dấu -)."""
    return "+" + s if v > 0 else s


# --------------------------------------------------------------------------- RSS

def parse_feed(raw: bytes) -> list[dict]:
    start = raw.find(b"<")
    root = ET.fromstring(raw[start:] if start > 0 else raw)
    out = []
    atom = "{http://www.w3.org/2005/Atom}"
    nodes = list(root.iter("item"))
    for it in nodes:
        out.append({
            "title": clean_text(it.findtext("title")),
            "link": (it.findtext("link") or "").strip(),
            "desc": clean_text(it.findtext("description")),
            "published": parse_date(it.findtext("pubDate")
                                    or it.findtext("{http://purl.org/dc/elements/1.1/}date")),
        })
    if not nodes:
        for e in root.iter(f"{atom}entry"):
            link_el = e.find(f"{atom}link")
            out.append({
                "title": clean_text(e.findtext(f"{atom}title")),
                "link": (link_el.get("href") if link_el is not None else "") or "",
                "desc": clean_text(e.findtext(f"{atom}summary") or e.findtext(f"{atom}content")),
                "published": parse_date(e.findtext(f"{atom}published") or e.findtext(f"{atom}updated")),
            })
    return out


def fetch_all_feeds(sources: list[dict]) -> tuple[list[dict], list[dict]]:
    jobs = [(src, url) for src in sources for url in src["feeds"]]

    def work(job):
        src, url = job
        try:
            items = parse_feed(http_get(url))
            return src, url, items, None
        except Exception as e:  # noqa: BLE001
            return src, url, [], f"{type(e).__name__}: {str(e)[:120]}"

    articles, seen, status = [], set(), {}
    with ThreadPoolExecutor(max_workers=12) as ex:
        for src, url, items, err in ex.map(work, jobs):
            st = status.setdefault(src["name"], {"name": src["name"], "home": src["home"],
                                                 "ok": False, "count": 0, "errors": []})
            if err:
                st["errors"].append(err)
                log(f"  ✗ {src['name']}: {url} — {err}")
                continue
            st["ok"] = True
            for it in items:
                if not it["title"] or not it["link"].startswith("http") or it["link"] in seen:
                    continue
                seen.add(it["link"])
                it["source"] = src["name"]
                articles.append(it)
                st["count"] += 1
    return articles, list(status.values())


# --------------------------------------------------------------------------- chấm điểm & gom cụm

_KW_CACHE: dict[str, re.Pattern] = {}


def kw_re(kw: str) -> re.Pattern:
    if kw not in _KW_CACHE:
        _KW_CACHE[kw] = re.compile(r"(?<!\w)" + re.escape(kw) + r"(?!\w)", re.IGNORECASE)
    return _KW_CACHE[kw]


def topic_scores(title: str, desc: str) -> dict[str, float]:
    t, d = title.lower(), desc.lower()
    scores = {}
    for topic, (weight, kws) in TOPIC_KEYWORDS.items():
        s = 0.0
        for kw in kws:
            r = kw_re(kw)
            if r.search(t):
                s += 2
            elif r.search(d):
                s += 1
        if s:
            scores[topic] = min(s, 6) * weight
    return scores


def relevance(a: dict, now: datetime) -> float:
    ts = topic_scores(a["title"], a["desc"])
    score = sum(sorted(ts.values(), reverse=True)[:2])  # tối đa 2 chủ đề mạnh nhất
    text = (a["title"] + " " + a["desc"]).lower()
    if any(kw_re(k).search(text) for k in NEGATIVE_KEYWORDS):
        score -= 8
    age_h = max(0.0, (now - a["published"]).total_seconds() / 3600)
    score += max(0.0, 2.0 - age_h / 12)  # tin càng mới càng được cộng (tối đa +2)
    a["topics"] = ts
    return score


STOP = {"của", "và", "là", "có", "cho", "với", "các", "những", "được", "trong", "khi", "từ",
        "đến", "về", "này", "đã", "sẽ", "một", "người", "theo", "tại", "vì", "bị", "hơn"}


def title_tokens(title: str) -> set[str]:
    words = re.sub(r"[^\w\s%.,-]", " ", title.lower()).split()
    words = [w.strip(".,") for w in words if w.strip(".,") and w not in STOP]
    return {f"{a} {b}" for a, b in zip(words, words[1:])}


def same_story(a: set[str], b: set[str]) -> bool:
    if not a or not b:
        return False
    inter = len(a & b)
    return inter >= 3 and inter / min(len(a), len(b)) >= 0.45


def cluster(articles: list[dict]) -> list[list[dict]]:
    """Gom các bài nói cùng một sự kiện (tiêu đề trùng nhiều cụm từ)."""
    clusters: list[list[dict]] = []
    sigs: list[set[str]] = []
    for a in sorted(articles, key=lambda x: -x["score"]):
        tok = title_tokens(a["title"])
        for i, sig in enumerate(sigs):
            if same_story(tok, sig):
                clusters[i].append(a)
                break
        else:
            clusters.append([a])
            sigs.append(tok)
    return clusters


def pick_candidates(articles: list[dict], now: datetime) -> list[dict]:
    for a in articles:
        a["score"] = relevance(a, now)
    groups = cluster(articles)
    reps = []
    for g in groups:
        rep = g[0]  # bài điểm cao nhất của cụm
        others, seen_src = [], {rep["source"]}
        for o in g[1:]:
            if o["source"] not in seen_src:
                seen_src.add(o["source"])
                others.append({"name": o["source"], "url": o["link"]})
        rep["also"] = others
        rep["coverage"] = len(seen_src)
        rep["final_score"] = rep["score"] + 1.5 * (len(seen_src) - 1)
        reps.append(rep)
    reps.sort(key=lambda x: -x["final_score"])

    picked, per_source, per_topic = [], {}, {}
    for r in reps:
        if r["final_score"] <= 0:
            continue
        topic = guess_category(r)
        if per_source.get(r["source"], 0) >= PER_SOURCE_CAP:
            continue
        if per_topic.get(topic, 0) >= PER_TOPIC_CAP.get(topic, 10):
            continue
        per_source[r["source"]] = per_source.get(r["source"], 0) + 1
        per_topic[topic] = per_topic.get(topic, 0) + 1
        picked.append(r)
        if len(picked) >= MAX_CANDIDATES:
            break
    for i, r in enumerate(picked, 1):
        r["id"] = f"c{i:02d}"
    return picked


# --------------------------------------------------------------------------- trích đoạn bài viết

class ParagraphExtractor(HTMLParser):
    SKIP = {"script", "style", "noscript", "figure", "figcaption", "aside", "nav",
            "footer", "form", "button", "svg", "iframe", "table"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.skip = 0
        self.in_p = False
        self.buf: list[str] = []
        self.paras: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag == "p":
            self.in_p, self.buf = True, []

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)
        elif tag == "p" and self.in_p:
            self.in_p = False
            text = WS_RE.sub(" ", "".join(self.buf)).strip()
            if len(text) >= 60:
                self.paras.append(unicodedata.normalize("NFC", text))

    def handle_data(self, data):
        if self.in_p and not self.skip:
            self.buf.append(data)


BOILERPLATE = re.compile(r"(bản quyền|©|đường dây nóng|liên hệ quảng cáo|tải ứng dụng|"
                         r"theo dõi .* trên|đọc thêm|xem thêm|giấy phép)", re.IGNORECASE)


def fetch_excerpt(a: dict) -> str:
    try:
        raw = http_get(a["link"], timeout=15, retries=0)
        parser = ParagraphExtractor()
        parser.feed(raw.decode("utf-8", errors="replace"))
    except Exception as e:  # noqa: BLE001
        log(f"  · không lấy được nội dung {a['link'][:80]}: {type(e).__name__}")
        return ""
    out, total = [], 0
    desc_head = a["desc"][:60]
    for p in parser.paras:
        if BOILERPLATE.search(p) or (desc_head and p.startswith(desc_head)):
            continue
        out.append(p)
        total += len(p)
        if total >= EXCERPT_CHARS:
            break
    text = " ".join(out)
    return text[:EXCERPT_CHARS].rsplit(" ", 1)[0] + "…" if len(text) > EXCERPT_CHARS else text


# --------------------------------------------------------------------------- số liệu thị trường

SJC_WANTED = [
    ("Vàng miếng SJC", "Vàng SJC 1L"),
    ("Vàng nhẫn SJC 99,99%", "Vàng nhẫn SJC 99,99% 1 chỉ"),
    ("Nữ trang 99,99%", "Nữ trang 99,99%"),
]


def fetch_sjc() -> dict:
    raw = http_get(
        "https://sjc.com.vn/GoldPrice/Services/PriceService.ashx",
        data=b"method=GetCurrentGoldPricesByBranch&BranchId=1",
        headers={"Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                 "X-Requested-With": "XMLHttpRequest", "Referer": "https://sjc.com.vn/"},
    )
    d = json.loads(raw)
    rows = []
    for label, prefix in SJC_WANTED:
        for x in d.get("data", []):
            if str(x.get("TypeName", "")).startswith(prefix):
                rows.append({"name": label, "buy": float(x["BuyValue"]), "sell": float(x["SellValue"])})
                break
    if not rows:
        raise ValueError("SJC: không tìm thấy dòng giá phù hợp")
    return {"source": "SJC", "url": "https://sjc.com.vn", "branch": "TP.HCM",
            "updated": to_iso(d.get("latestDate"), "%H:%M %d/%m/%Y"), "unit": "đồng/lượng", "rows": rows}


def fetch_world_gold() -> dict:
    try:
        d = json.loads(http_get("https://api.gold-api.com/price/XAU", timeout=15))
        return {"source": "gold-api.com", "url": "https://gold-api.com", "label": "Vàng giao ngay (XAU/USD)",
                "price": float(d["price"]), "updated": d.get("updatedAt")}
    except Exception as e:  # noqa: BLE001
        log(f"  gold-api lỗi ({type(e).__name__}), chuyển sang Yahoo Finance")
    d = json.loads(http_get("https://query1.finance.yahoo.com/v8/finance/chart/GC=F?range=5d&interval=1d"))
    meta = d["chart"]["result"][0]["meta"]
    return {"source": "Yahoo Finance (COMEX)", "url": "https://finance.yahoo.com/quote/GC=F",
            "label": "Vàng tương lai COMEX (GC=F)", "price": float(meta["regularMarketPrice"]),
            "updated": datetime.fromtimestamp(meta["regularMarketTime"], tz=timezone.utc).isoformat()}


def fetch_vcb() -> dict:
    raw = http_get("https://portal.vietcombank.com.vn/Usercontrols/TVPortal.TyGia/pXML.aspx?b=10")
    root = ET.fromstring(raw[raw.find(b"<ExrateList"):] if b"<ExrateList" in raw else raw)

    def num(v):
        v = (v or "").replace(",", "").strip()
        return float(v) if v and v != "-" else None

    rows = []
    wanted = ["USD", "EUR", "JPY", "CNY", "GBP"]
    found = {e.get("CurrencyCode"): e for e in root.iter("Exrate")}
    for code in wanted:
        e = found.get(code)
        if e is not None:
            rows.append({"code": code, "buy": num(e.get("Buy")), "transfer": num(e.get("Transfer")),
                         "sell": num(e.get("Sell"))})
    if not rows:
        raise ValueError("Vietcombank: không có dữ liệu tỷ giá")
    return {"source": "Vietcombank", "url": "https://www.vietcombank.com.vn/vi-VN/KHCN/Cong-cu-Tien-ich/Ty-gia",
            "updated": to_iso(root.findtext("DateTime"), "%m/%d/%Y %I:%M:%S %p"), "unit": "đồng", "rows": rows}


def previous_report(today: str) -> dict | None:
    if not ARCHIVE_DIR.exists():
        return None
    older = sorted(p.stem for p in ARCHIVE_DIR.glob("*.json") if p.stem < today)
    if not older:
        return None
    try:
        return json.loads((ARCHIVE_DIR / f"{older[-1]}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def fetch_market(today: str) -> dict:
    market: dict = {"fetched_at": datetime.now(VN_TZ).isoformat(timespec="seconds"), "errors": []}
    for key, fn in (("gold_domestic", fetch_sjc), ("gold_world", fetch_world_gold), ("fx", fetch_vcb)):
        try:
            market[key] = fn()
            log(f"  ✓ {key}")
        except Exception as e:  # noqa: BLE001
            market[key] = None
            market["errors"].append(f"{key}: {type(e).__name__}: {str(e)[:120]}")
            log(f"  ✗ {key}: {type(e).__name__}: {e}")

    usd = next((r for r in (market["fx"] or {}).get("rows", []) if r["code"] == "USD"), None)
    world = market["gold_world"]
    if usd and usd.get("sell") and world:
        conv = world["price"] * usd["sell"] * LUONG_PER_OUNCE
        derived = {"world_vnd_per_luong": round(conv), "usd_rate_used": usd["sell"]}
        sjc_bar = next((r for r in (market["gold_domestic"] or {}).get("rows", [])
                        if r["name"] == "Vàng miếng SJC"), None)
        if sjc_bar:
            derived["spread_sjc_vs_world"] = round(sjc_bar["sell"] - conv)
        market["derived"] = derived

    # So sánh với bản tin trước
    prev = previous_report(today)
    pm = (prev or {}).get("market") or {}
    if prev:
        market["compared_with"] = prev.get("date")
    if market["gold_domestic"] and pm.get("gold_domestic"):
        old = {r["name"]: r for r in pm["gold_domestic"]["rows"]}
        for r in market["gold_domestic"]["rows"]:
            if r["name"] in old:
                r["buy_change"] = r["buy"] - old[r["name"]]["buy"]
                r["sell_change"] = r["sell"] - old[r["name"]]["sell"]
    if world and pm.get("gold_world") and pm["gold_world"].get("price"):
        world["change"] = round(world["price"] - pm["gold_world"]["price"], 2)
        world["change_pct"] = round(world["change"] / pm["gold_world"]["price"] * 100, 2)
    if market["fx"] and pm.get("fx"):
        old = {r["code"]: r for r in pm["fx"]["rows"]}
        for r in market["fx"]["rows"]:
            o = old.get(r["code"])
            if o and r.get("sell") is not None and o.get("sell") is not None:
                r["sell_change"] = round(r["sell"] - o["sell"], 2)
    return market


def human_time(iso: str | None) -> str | None:
    try:
        return datetime.fromisoformat(iso).astimezone(VN_TZ).strftime("%H:%M %d/%m/%Y") if iso else None
    except ValueError:
        return iso


def market_for_llm(m: dict) -> dict:
    """Chuyển số liệu sang dạng chữ (định dạng Việt Nam) để LLM trích dẫn chính xác."""
    out: dict = {}
    if m.get("gold_domestic"):
        g = m["gold_domestic"]
        rows = []
        for r in g["rows"]:
            row = {"loai": r["name"], "mua_vao": f"{fmt_trieu(r['buy'])} triệu đồng/lượng",
                   "ban_ra": f"{fmt_trieu(r['sell'])} triệu đồng/lượng"}
            if "sell_change" in r:
                row["thay_doi_gia_ban_so_voi_ban_tin_truoc"] = (
                    "không đổi" if r["sell_change"] == 0 else
                    f"{'tăng' if r['sell_change'] > 0 else 'giảm'} {fmt_trieu(abs(r['sell_change']))} triệu đồng/lượng")
            rows.append(row)
        out["vang_trong_nuoc"] = {"nguon": f"SJC ({g['branch']})", "cap_nhat": human_time(g.get("updated")),
                                  "bang_gia": rows}
    else:
        out["vang_trong_nuoc"] = None
    if m.get("gold_world"):
        w = m["gold_world"]
        d = {"nguon": w["source"], "loai": w["label"], "gia": f"{fmt_vn(w['price'], 1)} USD/ounce"}
        if "change" in w:
            d["thay_doi_so_voi_ban_tin_truoc"] = f"{signed(fmt_vn(w['change'], 1), w['change'])} USD ({signed(fmt_vn(w['change_pct'], 2), w['change_pct'])}%)"
        if m.get("derived"):
            d["quy_doi"] = (f"khoảng {fmt_trieu(m['derived']['world_vnd_per_luong'])} triệu đồng/lượng "
                            f"(theo giá bán USD Vietcombank, chưa gồm thuế, phí)")
            if "spread_sjc_vs_world" in m["derived"]:
                d["chenh_lech_vang_mieng_SJC_so_voi_the_gioi"] = f"{fmt_trieu(m['derived']['spread_sjc_vs_world'])} triệu đồng/lượng"
        out["vang_the_gioi"] = d
    else:
        out["vang_the_gioi"] = None
    if m.get("fx"):
        fx = {}
        for r in m["fx"]["rows"]:
            dec = 2 if r["code"] == "JPY" else 0
            item = {"mua_chuyen_khoan": fmt_vn(r["transfer"], dec) if r["transfer"] else None,
                    "ban_ra": fmt_vn(r["sell"], dec) if r["sell"] else None}
            if "sell_change" in r:
                item["thay_doi_gia_ban"] = signed(fmt_vn(r["sell_change"], dec), r["sell_change"])
            fx[f"{r['code']}/VND"] = item
        out["ty_gia_vietcombank"] = {"cap_nhat": human_time(m["fx"].get("updated")), "don_vi": "đồng", **fx}
    else:
        out["ty_gia_vietcombank"] = None
    return out


# --------------------------------------------------------------------------- LLM

class LLMError(RuntimeError):
    pass


def extract_json(text: str) -> dict:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("không tìm thấy JSON trong phản hồi")
    chunk = text[start:end + 1]
    try:
        return json.loads(chunk)
    except json.JSONDecodeError:
        return json.loads(re.sub(r",\s*([}\]])", r"\1", chunk))  # bỏ dấu phẩy thừa


def call_llm(system_prompt: str, user_prompt: str) -> tuple[dict, str, dict]:
    api_key = os.environ.get("LLM_API_KEY", "").strip()
    if not api_key:
        raise LLMError("chưa cấu hình LLM_API_KEY")
    base = (os.environ.get("LLM_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")
    models = [m.strip() for m in (os.environ.get("LLM_MODELS") or DEFAULT_MODELS).split(",") if m.strip()]
    max_tokens = int(os.environ.get("LLM_MAX_TOKENS") or 24000)
    timeout = int(os.environ.get("LLM_TIMEOUT") or 600)
    thinking_pref = os.environ.get("LLM_THINKING", "1") != "0"

    errors = []
    for model in models:
        for attempt in (1, 2):
            # Lần 2 tắt suy luận: tránh trường hợp suy luận dùng hết max_tokens.
            thinking = thinking_pref and attempt == 1
            body = {
                "model": model,
                "messages": [{"role": "system", "content": system_prompt},
                             {"role": "user", "content": user_prompt}],
                "temperature": 0.3,
                "top_p": 0.9,
                "max_tokens": max_tokens,
            }
            if not thinking:
                body["chat_template_kwargs"] = {"enable_thinking": False}
            log(f"  → gọi {model} (lần {attempt}, thinking={'bật' if thinking else 'tắt'})")
            t0 = time.time()
            try:
                req = urllib.request.Request(
                    f"{base}/chat/completions",
                    data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                    headers={"Authorization": f"Bearer {api_key}",
                             "Content-Type": "application/json; charset=utf-8"},
                )
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    payload = json.loads(resp.read())
                choice = payload["choices"][0]
                content = choice["message"].get("content") or ""
                if not content.strip():
                    raise ValueError(f"phản hồi rỗng (finish_reason={choice.get('finish_reason')})")
                parsed = extract_json(content)
                if not isinstance(parsed, dict) or not isinstance(parsed.get("tin"), list) or not parsed["tin"]:
                    raise ValueError("JSON thiếu mảng 'tin'")
                usage = payload.get("usage") or {}
                log(f"  ✓ {model} trả lời sau {time.time() - t0:.0f}s, "
                    f"{usage.get('prompt_tokens', '?')} token vào / {usage.get('completion_tokens', '?')} token ra")
                return parsed, model, {k: usage.get(k) for k in ("prompt_tokens", "completion_tokens", "total_tokens")}
            except urllib.error.HTTPError as e:
                detail = e.read()[:300].decode("utf-8", "replace")
                errors.append(f"{model}: HTTP {e.code} {detail}")
                log(f"  ✗ {model}: HTTP {e.code} {detail}")
                if e.code in (400, 401, 403, 404):
                    break  # lỗi cấu hình/quyền: chuyển model khác, không thử lại
            except Exception as e:  # noqa: BLE001
                errors.append(f"{model}: {type(e).__name__}: {str(e)[:200]}")
                log(f"  ✗ {model}: {type(e).__name__}: {str(e)[:200]}")
            time.sleep(5)
    raise LLMError(" | ".join(errors)[:800])


def build_user_prompt(date: str, market: dict, candidates: list[dict]) -> str:
    data = {
        "ngay_ban_tin": date,
        "du_lieu_thi_truong": market_for_llm(market),
        "ung_vien": [
            {
                "id": c["id"],
                "bao": c["source"],
                "thoi_gian": c["published"].astimezone(VN_TZ).strftime("%H:%M %d/%m/%Y"),
                "tieu_de": c["title"],
                "sapo": c["desc"][:500],
                "trich_doan": c.get("excerpt", ""),
                "so_bao_cung_dua": c.get("coverage", 1),
            }
            for c in candidates
        ],
    }
    return (
        f"Dữ liệu bản tin sáng ngày {date} ({len(candidates)} tin ứng viên). "
        "Hãy thực hiện đúng các bước trong hướng dẫn và chỉ trả về JSON.\n\n"
        + json.dumps(data, ensure_ascii=False, indent=1)
    )


# --------------------------------------------------------------------------- xuất dữ liệu

def as_str_list(v, limit: int) -> list[str]:
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, list):
        return []
    return [str(x).strip() for x in v if str(x).strip()][:limit]


def guess_category(c: dict) -> str:
    topics = c.get("topics") or {}
    return max(topics, key=topics.get) if topics else "vi-mo"


def make_item(c: dict, llm: dict | None) -> dict:
    llm = llm or {}
    cat = str(llm.get("chu_de") or "").strip().lower()
    return {
        "id": c["id"],
        "category": cat if cat in CATEGORIES else guess_category(c),
        "headline": str(llm.get("tieu_de") or c["title"]).strip(),
        "summary": str(llm.get("tom_tat") or c["desc"][:400]).strip(),
        "key_figures": as_str_list(llm.get("so_lieu"), 3),
        "impact": str(llm.get("tac_dong") or "").strip(),
        "ai": bool(llm),
        "original_title": c["title"],
        "source": {"name": c["source"], "url": c["link"],
                   "published": c["published"].astimezone(VN_TZ).isoformat(timespec="minutes")},
        "also": c.get("also", [])[:4],
    }


def assemble_items(llm_items: list, candidates: list[dict]) -> list[dict]:
    by_id = {c["id"]: c for c in candidates}
    items, used = [], set()
    for it in llm_items or []:
        if not isinstance(it, dict):
            continue
        cid = str(it.get("id", "")).strip()
        if cid in by_id and cid not in used:
            used.add(cid)
            items.append(make_item(by_id[cid], it))
        if len(items) >= TOP_N:
            break
    for c in candidates:  # bù tin theo điểm sơ bộ nếu LLM trả thiếu
        if len(items) >= TOP_N:
            break
        if c["id"] not in used:
            used.add(c["id"])
            items.append(make_item(c, None))
    for rank, it in enumerate(items, 1):
        it["rank"] = rank
    return items


def write_outputs(report: dict) -> None:
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    (ARCHIVE_DIR / f"{report['date']}.json").write_text(text, encoding="utf-8")
    (DATA_DIR / "latest.json").write_text(text, encoding="utf-8")
    dates = sorted((p.stem for p in ARCHIVE_DIR.glob("*.json")), reverse=True)
    index = {"latest": dates[0] if dates else report["date"], "dates": dates,
             "updated_at": report["generated_at"]}
    (DATA_DIR / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")


# --------------------------------------------------------------------------- main

def main() -> int:
    ap = argparse.ArgumentParser(description="Tạo bản tin tài chính – vàng – kinh tế")
    ap.add_argument("--no-llm", action="store_true", help="không gọi LLM (chỉ xếp hạng theo từ khóa)")
    ap.add_argument("--hours", type=int, default=24, help="lấy tin trong N giờ qua (mặc định 24)")
    ap.add_argument("--dry-run", action="store_true", help="in prompt gửi LLM ra stdout, không gọi LLM, không ghi file")
    args = ap.parse_args()

    load_dotenv()
    now = datetime.now(VN_TZ)
    today = now.strftime("%Y-%m-%d")
    sources = json.loads(SOURCES_FILE.read_text(encoding="utf-8"))["sources"]

    log(f"1/5 Đọc RSS từ {len(sources)} báo")
    articles, source_status = fetch_all_feeds(sources)
    recent = []
    for hours in (args.hours, args.hours + 12, args.hours + 24):
        recent = [a for a in articles if a["published"]
                  and timedelta(hours=-2) <= now - a["published"] <= timedelta(hours=hours)]
        if len(recent) >= 40:
            break
    log(f"  {len(articles)} bài, {len(recent)} bài trong {hours} giờ qua")
    if not recent:
        log("Không có bài nào — giữ nguyên dữ liệu cũ.")
        gh_warning("Không thu thập được bài báo nào; bản tin hôm nay không được cập nhật.")
        return 1

    log("2/5 Chấm điểm, gom cụm và chọn ứng viên")
    candidates = pick_candidates(recent, now)
    log(f"  {len(candidates)} ứng viên")

    log("3/5 Lấy trích đoạn bài viết")
    with ThreadPoolExecutor(max_workers=8) as ex:
        for c, excerpt in zip(candidates, ex.map(fetch_excerpt, candidates)):
            c["excerpt"] = excerpt

    log("4/5 Lấy số liệu thị trường")
    market = fetch_market(today)

    system_prompt = PROMPT_FILE.read_text(encoding="utf-8")
    user_prompt = build_user_prompt(today, market, candidates)
    if args.dry_run:
        print(user_prompt)
        log(f"Dry run: prompt {len(user_prompt):,} ký tự")
        return 0

    log("5/5 Tổng hợp bằng LLM")
    llm_out, model, usage, llm_error = {}, None, {}, None
    if args.no_llm:
        llm_error = "chạy với --no-llm"
    else:
        try:
            llm_out, model, usage = call_llm(system_prompt, user_prompt)
        except LLMError as e:
            llm_error = str(e)
            log(f"  LLM thất bại, dùng xếp hạng theo từ khóa: {llm_error}")
            gh_warning(f"Không gọi được LLM, bản tin dùng chế độ không AI: {llm_error[:300]}")

    report = {
        "schema": 1,
        "date": today,
        "generated_at": now.isoformat(timespec="seconds"),
        "ai": {"enabled": bool(llm_out), "model": model, "usage": usage, "error": llm_error},
        "overview": str(llm_out.get("tong_quan") or "").strip() or None,
        "highlights": as_str_list(llm_out.get("diem_nhan"), 5),
        "gold_outlook": str(llm_out.get("nhan_dinh_vang") or "").strip() or None,
        "watchlist": as_str_list(llm_out.get("can_theo_doi"), 4),
        "items": assemble_items(llm_out.get("tin") or [], candidates),
        "market": market,
        "stats": {"articles_total": len(articles), "articles_recent": len(recent),
                  "window_hours": hours, "candidates": len(candidates)},
        "sources": [{"name": s["name"], "home": s["home"], "ok": s["ok"],
                     "recent": sum(1 for a in recent if a["source"] == s["name"])} for s in source_status],
    }
    write_outputs(report)
    log(f"Xong: data/archive/{today}.json ({len(report['items'])} tin, AI={'có' if llm_out else 'không'})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
