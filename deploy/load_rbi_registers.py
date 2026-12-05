"""Load RBI's own lender lists into BigQuery (table `lender_register`).

    python3 deploy/load_rbi_registers.py PROJECT [--dry-run]

Downloads, from rbi.org.in:
  * List of NBFCs and ARCs registered with the RBI (XLSX)            -> kind=nbfc, status=registered
  * List of NBFCs and ARCs whose CoR has been cancelled (XLSX)       -> kind=nbfc, status=cancelled
  * List of Scheduled Commercial Banks (HTML page, by bank group)    -> kind=bank, status=scheduled

The spreadsheets' layout has changed over the years, so columns are found by their
headings ("name", "registration"/"CoR", "classification"/"category", "layer"). The
table is replaced only after every source parsed and passed sanity checks; a failed
download leaves the previous table untouched. Re-run whenever RBI updates its lists
(quarterly).
"""

from __future__ import annotations

import io
import json
import re
import subprocess
import sys
import tempfile
from datetime import date
from html.parser import HTMLParser
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from backend.registers import normalise

NBFC_PAGE = "https://rbi.org.in/Scripts/BS_NBFCList.aspx"
REGISTERED = "https://rbidocs.rbi.org.in/rdocs/content/DOCs/List_of_NBFCs_and_ARCs_registered_with_the_RBI.XLSX"
CANCELLED = "https://rbidocs.rbi.org.in/rdocs/content/DOCs/List_of_NBFCs_and_ARCs_whose_CoR_has_been_cancelled_by_the_RBI.XLSX"
BANKS = "https://www.rbi.org.in/scripts/bs_viewcontent.aspx?Id=3657"
DATASET, TABLE, LOCATION = "hrin_sahayta", "lender_register", "asia-south1"
SCHEMA = (
    "name:STRING,norm_name:STRING,kind:STRING,status:STRING,category:STRING,"
    "cor_number:STRING,regional_office:STRING,as_of:DATE,source:STRING"
)
MONTHS = [
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
]


_SESSION = requests.Session()
_SESSION.headers.update(
    {
        "User-Agent": (
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-IN,en;q=0.9",
    }
)
OLE = bytes.fromhex("d0cf11e0")


def get(url: str, referer: str | None = None) -> bytes:
    """Fetch like a browser: RBI's file host can refuse bare scripted requests."""
    headers = {"Referer": referer} if referer else {}
    r = _SESSION.get(url, headers=headers, timeout=120, allow_redirects=True)
    r.raise_for_status()
    return r.content


def describe(blob: bytes) -> str:
    if blob[:2] == b"PK":
        kind = "xlsx"
    elif blob[:4] == OLE:
        kind = "xls"
    elif blob[:4] == b"%PDF":
        kind = "pdf"
    elif blob.lstrip()[:1] == b"<":
        kind = "html/text"
    else:
        kind = "unknown"
    return f"{kind}, {len(blob)} bytes, starts {blob[:80]!r}"


def _need(module: str):
    try:
        return __import__(module)
    except ImportError:
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--user", module], check=True)
        return __import__(module)


def spreadsheet_rows(blob: bytes):
    """Yield rows from an .xlsx or legacy .xls file; None marks the start of each sheet."""
    if blob[:2] == b"PK":
        openpyxl = _need("openpyxl")
        wb = openpyxl.load_workbook(io.BytesIO(blob), read_only=True, data_only=True)
        for ws in wb.worksheets:
            yield None
            yield from ws.iter_rows(values_only=True)
        return
    if blob[:4] == OLE:
        xlrd = _need("xlrd")
        book = xlrd.open_workbook(file_contents=blob)
        for sh in book.sheets():
            yield None
            for i in range(sh.nrows):
                yield sh.row_values(i)
        return
    raise ValueError("not a spreadsheet: " + describe(blob))


def as_of_from(text: str) -> str | None:
    m = re.search(
        r"(january|february|march|april|may|june|july|august|september|october|november|december)\s+(\d{1,2}),\s*(\d{4})",
        text,
        re.I,
    )
    if not m:
        return None
    return date(int(m.group(3)), MONTHS.index(m.group(1).lower()) + 1, int(m.group(2))).isoformat()


def _find(low: list[str], *keys: str) -> int | None:
    return next((i for i, c in enumerate(low) if any(k in c for k in keys)), None)


def _cell(cells: list[str], i: int | None) -> str | None:
    return (cells[i] if i is not None and i < len(cells) else "") or None


def parse_xlsx(blob: bytes, status: str, as_of: str | None, source: str) -> list[dict]:
    out: list[dict] = []
    cols: dict[str, int | None] | None = None
    for row in spreadsheet_rows(blob):
        if row is None:  # a new sheet: find its header row again
            cols = None
            continue
        cells = ["" if v is None else str(v).strip() for v in row]
        low = [c.lower() for c in cells]
        if cols is None:
            if as_of is None:
                as_of = as_of_from(" ".join(cells)) or as_of
            name_i = next((i for i, c in enumerate(low) if "name" in c and "office" not in c), None)
            has_regn = any(("regn" in c or "registration" in c or "cor" in c) for c in low)
            if name_i is not None and has_regn:
                cols = {
                    "name": name_i,
                    "cor": _find(low, "regn", "registration no", "cor no", "certificate"),
                    "cat": _find(low, "classification", "category", "activity"),
                    "layer": _find(low, "layer"),
                    "ro": _find(low, "regional office", "regional"),
                }
            continue
        name = _cell(cells, cols["name"]) or ""
        if not name or name.lower().startswith(("name", "total")) or len(name) < 3:
            continue
        cat = " / ".join(x for x in (_cell(cells, cols["cat"]), _cell(cells, cols["layer"])) if x)
        out.append(
            {
                "name": re.sub(r"\s+", " ", name),
                "norm_name": normalise(name),
                "kind": "nbfc",
                "status": status,
                "category": cat or None,
                "cor_number": _cell(cells, cols["cor"]),
                "regional_office": _cell(cells, cols["ro"]),
                "as_of": as_of,
                "source": source,
            }
        )
    return out


class _BankPage(HTMLParser):
    """Collects (bank group heading, bank name) from the SCB page's tables."""

    GROUPS = (
        "SBI & Nationalised Banks",
        "Domestic Private Sector Banks",
        "Small Finance Banks",
        "Payments Banks",
        "Regional Rural Banks",
        "Foreign banks in India",
        "Local Area Banks",
    )

    def __init__(self) -> None:
        super().__init__()
        self.group = None
        self.cells: list[str] = []
        self.cell = None
        self.banks: list[tuple[str, str]] = []

    def handle_starttag(self, tag, attrs):
        if tag in ("td", "th"):
            self.cell = []
        elif tag == "tr":
            self.cells = []

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.cell is not None:
            self.cells.append(" ".join("".join(self.cell).split()))
            self.cell = None
        elif tag == "tr":
            c = [x for x in self.cells if x]
            if len(c) >= 2 and re.fullmatch(r"\d+\.?", c[0]) and self.group:
                self.banks.append((self.group, c[1]))

    def handle_data(self, data):
        text = " ".join(data.split())
        for g in self.GROUPS:
            if text.lower().startswith(g.lower()):
                self.group = g
        if self.cell is not None:
            self.cell.append(data)


def parse_banks(html: str, source: str) -> list[dict]:
    p = _BankPage()
    p.feed(html)
    today = date.today().isoformat()
    return [
        {
            "name": name,
            "norm_name": normalise(name),
            "kind": "bank",
            "status": "scheduled",
            "category": group,
            "cor_number": None,
            "regional_office": None,
            "as_of": today,
            "source": source,
        }
        for group, name in p.banks
    ]


def main() -> int:
    project = sys.argv[1]
    dry = "--dry-run" in sys.argv
    page = get(NBFC_PAGE).decode("utf-8", "ignore")
    page_as_of = as_of_from(re.sub(r"<[^>]+>", " ", page))
    print(f"  NBFC list date on rbi.org.in: {page_as_of}")
    reg_blob = get(REGISTERED, referer=NBFC_PAGE)
    can_blob = get(CANCELLED, referer=NBFC_PAGE)
    print(f"  registered file: {describe(reg_blob)[:120]}")
    print(f"  cancelled file:  {describe(can_blob)[:120]}")
    reg = parse_xlsx(
        reg_blob, "registered", page_as_of, "RBI: List of NBFCs and ARCs registered with the RBI"
    )
    can = parse_xlsx(
        can_blob,
        "cancelled",
        page_as_of,
        "RBI: List of NBFCs and ARCs whose CoR has been cancelled by the RBI",
    )
    banks = parse_banks(
        get(BANKS).decode("utf-8", "ignore"), "RBI: List of Scheduled Commercial Banks"
    )
    print(
        f"  registered NBFCs/ARCs: {len(reg)}   cancelled: {len(can)}   scheduled banks: {len(banks)}"
    )
    names = {r["name"].lower() for r in reg}
    checks = {
        "registered list looks complete (>3000 rows)": len(reg) > 3000,
        "cancelled list parsed": len(can) > 100,
        "bank list looks complete (>80 banks)": len(banks) > 80,
        "HDFC Bank is a scheduled bank": any("hdfc bank" in b["name"].lower() for b in banks),
        "Bajaj Finance is a registered NBFC": any(n.startswith("bajaj finance") for n in names),
    }
    for k, ok in checks.items():
        print(f"  {'ok ' if ok else 'FAIL'} {k}")
    if not all(checks.values()):
        print("  Not loading: the downloads did not look right. The previous table is unchanged.")
        return 1
    if dry:
        print("  Dry run: nothing loaded.")
        return 0
    with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False, encoding="utf-8") as f:
        for row in reg + can + banks:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        path = f.name
    r = subprocess.run(
        [
            "bq",
            f"--project_id={project}",
            f"--location={LOCATION}",
            "load",
            "--replace",
            "--source_format=NEWLINE_DELIMITED_JSON",
            f"{project}:{DATASET}.{TABLE}",
            path,
            SCHEMA,
        ],
        capture_output=True,
        text=True,
    )
    print("  lender_register:", "loaded" if r.returncode == 0 else r.stderr[-400:])
    return r.returncode


if __name__ == "__main__":
    sys.exit(main())
