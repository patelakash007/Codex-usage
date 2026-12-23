"""Prepare public aggregate examples without copying local records or notes."""
import csv
import io
import re
from pathlib import Path


SUMMARY_END = "<!-- end automatic summary -->"
PUBLIC_CSVS = ("history.csv", "daily_history.csv", "plan_history.csv")
PUBLIC_COLUMNS = {
    "history.csv": {
        "timestamp", "trigger", "version", "plan_as_of", "rate_id", "live", "measured",
        "quality", "sessions", "models", "catalog", "plan", "short", "short_reset",
        "short_min", "week", "week_reset", "week_min", "reset_credits", "fresh_in",
        "cache_read", "out", "thinking", "visible", "total", "cost", "cost_uncached",
        "cost_fresh", "cost_cache", "cost_thinking", "cost_visible", "calls",
        "cache_saved", "cache_hit_pct", "thinking_pct", "unpriced", "alerts",
    },
    "daily_history.csv": {
        "day", "rate", "fresh_in", "cache_read", "out", "thinking", "visible", "total",
        "cost", "cost_uncached", "cost_fresh", "cost_cache", "cost_thinking",
        "cost_visible", "calls", "cache_saved", "cache_hit_pct", "thinking_pct",
        "unpriced",
    },
    "plan_history.csv": {
        "window", "plan", "start", "end", "as_of", "start_utc", "end_utc", "as_of_utc",
        "status", "used_pct", "accounting_complete",
    },
}
_PRIVATE_TEXT = (
    re.compile(r"\b(?:sk-(?:proj-)?[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{20,})\b"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._-]{20,}\b", re.I),
    re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    re.compile(r"\b(?:thread|turn|session|conversation)[_-]?id\b", re.I),
)
_PRIVATE_PAYMENT = (
    re.compile(r"\bmanual bill period\b", re.I),
    re.compile(r"\bpaid\s+(?:USD|INR)\s*[0-9]", re.I),
    re.compile(r"₹\s*[0-9]"),
    re.compile(r"\btotal paid\b", re.I),
)


def validate_public_text(text):
    if 'name="private-report"' in text.lower():
        raise ValueError("A private report cannot be published.")
    for pattern in _PRIVATE_TEXT:
        if pattern.search(text):
            raise ValueError("Public output contains a credential, email, or raw ID.")
    for pattern in _PRIVATE_PAYMENT:
        if pattern.search(text):
            raise ValueError("Public output contains private payment information.")
    if "PRIVATE_USER_TEXT" in text or "PRIVATE_TOOL_ARGUMENTS" in text:
        raise ValueError("Public output contains a private-content marker.")


def _public_findings(text):
    if SUMMARY_END not in text:
        raise ValueError("FINDINGS.md is missing its automatic-summary boundary.")
    text = text.split(SUMMARY_END, 1)[0].rstrip()
    text = text.replace("[Guide](README.md)", "[Guide](../README.md)")
    result = f"{text}\n\n{SUMMARY_END}\n"
    validate_public_text(result)
    return result


def root_findings_publishable(root):
    path = Path(root) / "FINDINGS.md"
    if not path.is_file():
        return False
    text = path.read_text(encoding="utf-8")
    if SUMMARY_END not in text or text.split(SUMMARY_END, 1)[1].strip():
        return False
    try:
        validate_public_text(text)
    except ValueError:
        return False
    return True


def _public_csv(path):
    with path.open(newline="", encoding="utf-8") as source:
        reader = csv.DictReader(source)
        if not reader.fieldnames:
            raise ValueError(f"{path.name} has no CSV header.")
        if len(set(reader.fieldnames)) != len(reader.fieldnames):
            raise ValueError(f"{path.name} has duplicate CSV columns.")
        allowed = PUBLIC_COLUMNS.get(path.name, set())
        fields = [name for name in reader.fieldnames if name in allowed]
        if not fields:
            raise ValueError(f"{path.name} has no public columns.")
        output = io.StringIO(newline="")
        writer = csv.DictWriter(output, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for row in reader:
            writer.writerow({name: row.get(name, "") for name in fields})
    result = output.getvalue()
    validate_public_text(result)
    return result


def build_snapshot(root):
    root = Path(root)
    report_path = root / "report.html"
    findings_path = root / "FINDINGS.md"
    if not report_path.is_file() or not findings_path.is_file():
        raise FileNotFoundError("Run codex-watch refresh before publishing a snapshot.")

    report = report_path.read_text(encoding="utf-8")
    validate_public_text(report)
    findings = _public_findings(findings_path.read_text(encoding="utf-8"))
    files = {
        "examples/report.html": report,
        "examples/FINDINGS.md": findings,
    }
    for name in PUBLIC_CSVS:
        source = root / name
        if not source.is_file():
            raise FileNotFoundError(f"Missing aggregate source file: {name}")
        files[f"examples/{name}"] = _public_csv(source)
    return files


def publish_snapshot(root):
    root = Path(root)
    files = build_snapshot(root)
    for relative, content in files.items():
        destination = root / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_name(destination.name + ".tmp")
        temporary.write_text(content, encoding="utf-8")
        temporary.replace(destination)
    return tuple(files)


if __name__ == "__main__":
    for path in publish_snapshot(Path(__file__).resolve().parent):
        print(f"Prepared {path}")
