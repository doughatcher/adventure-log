#!/usr/bin/env python3
"""Check recording bounds locally. Public imports are disabled.

Use --dry-run with synthetic data for diagnostics. Send only reviewed journal
prose to the public repository. Raw audio and transcripts stay private.
"""
from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
CAMPAIGNS_FILE = REPO / "data" / "campaigns.yaml"

# `**Speaker:** [1:02:03] text` or `**Speaker:** [12:04] text`
TURN = re.compile(r"^\*\*(?P<speaker>[^*]+):\*\*\s*(?:\[(?P<stamp>\d+:\d{2}(?::\d{2})?)\]\s*)?(?P<text>.*)$")


def known_campaigns() -> list[str]:
    """Campaign slugs from data/campaigns.yaml.

    Parsed by hand rather than with PyYAML: this script runs from a Transcripts
    hook on a Mac that has no say in this repository's Python environment, and
    a missing dependency here fails the import of a session that has already
    happened and cannot be recorded again.
    """
    if not CAMPAIGNS_FILE.exists():
        return []
    return re.findall(r"^-?\s*slug:\s*(\S+)", CAMPAIGNS_FILE.read_text(), re.MULTILINE)


def parse_iso(value: str) -> dt.datetime:
    return dt.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))


def stamp_seconds(stamp: str) -> int:
    parts = [int(p) for p in stamp.split(":")]
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    return parts[0] * 60 + parts[1]


def frontmatter_value(text: str, key: str) -> str | None:
    if not text.startswith("---\n"):
        return None
    end = text.find("\n---\n", 4)
    if end == -1:
        return None
    for line in text[4:end].splitlines():
        if line.startswith(f"{key}:"):
            return line.split(":", 1)[1].strip().strip("\"'")
    return None


def transcript_section(text: str) -> list[str]:
    """The lines under `## Transcript`, which is where the turns live."""
    marker = "\n## Transcript"
    at = text.find(marker)
    if at == -1:
        return []
    return text[at + len(marker):].splitlines()


class Refusal(Exception):
    """Raised when the session cannot be trimmed safely."""


def collect_turns(paths: list[Path], session_start: dt.datetime,
                  session_end: dt.datetime | None) -> tuple[list[tuple[dt.datetime, str, str]], dict]:
    turns: list[tuple[dt.datetime, str, str]] = []
    stats = {"documents": 0, "kept": 0, "dropped_before_session": 0, "dropped_after_session": 0}

    for path in paths:
        text = path.read_text(encoding="utf-8")
        recorded_at_raw = frontmatter_value(text, "recorded_at")
        if not recorded_at_raw:
            raise Refusal(f"{path.name} has no `recorded_at` — cannot place it on a timeline")
        recorded_at = parse_iso(recorded_at_raw)

        lines = transcript_section(text)
        if not lines:
            continue
        stats["documents"] += 1

        saw_stamp = False
        pending: list[tuple[dt.datetime, str, str]] = []
        for line in lines:
            m = TURN.match(line.strip())
            if not m:
                continue
            stamp = m.group("stamp")
            body = m.group("text").strip()
            if not body:
                continue
            if stamp is None:
                # Unstamped turn. Harmless if the whole document is inside the
                # session; otherwise there is no way to know which side of the
                # boundary it falls on.
                at = recorded_at
            else:
                saw_stamp = True
                at = recorded_at + dt.timedelta(seconds=stamp_seconds(stamp))
            pending.append((at, m.group("speaker").strip(), body))

        if not saw_stamp and recorded_at < session_start:
            raise Refusal(
                f"{path.name} starts at {recorded_at:%H:%M} — before the session began at "
                f"{session_start:%H:%M} — and its turns carry no timestamps, so the part "
                f"before the session cannot be identified and removed."
            )

        for at, speaker, body in pending:
            if at < session_start:
                stats["dropped_before_session"] += 1
                continue
            if session_end and at > session_end:
                stats["dropped_after_session"] += 1
                continue
            turns.append((at, speaker, body))
            stats["kept"] += 1

    turns.sort(key=lambda t: t[0])
    return turns, stats


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--campaign", required=True,
                    help="Which campaign was played — a slug from data/campaigns.yaml")
    ap.add_argument("--slug", required=True, help="Archive folder name, e.g. 2026-08-31-1927")
    ap.add_argument("--started-at", required=True)
    ap.add_argument("--ended-at")
    ap.add_argument("--transcripts", required=True,
                    help="Newline-separated transcript paths (Transcripts' ${transcripts})")
    ap.add_argument("--branch")
    ap.add_argument("--dry-run", action="store_true", help="Write nothing; print what would happen")
    ap.add_argument("--no-pr", action="store_true", help="Legacy flag. All writes disabled")
    args = ap.parse_args()

    campaigns = known_campaigns()
    if campaigns and args.campaign not in campaigns:
        print(f"✗ unknown campaign '{args.campaign}'. Known: {', '.join(campaigns)}", file=sys.stderr)
        return 1

    session_start = parse_iso(args.started_at)
    session_end = parse_iso(args.ended_at) if args.ended_at else None
    paths = [Path(p.strip()) for p in args.transcripts.splitlines() if p.strip()]
    missing = [p for p in paths if not p.exists()]
    if missing:
        print(f"✗ missing transcript(s): {', '.join(p.name for p in missing)}", file=sys.stderr)
        return 1
    if not paths:
        print("✗ no transcripts given", file=sys.stderr)
        return 1

    try:
        turns, stats = collect_turns(paths, session_start, session_end)
    except Refusal as e:
        print(f"✗ refusing to import: {e}", file=sys.stderr)
        print("  Nothing was written. Trim the transcript by hand if you want this session "
              "published.", file=sys.stderr)
        return 2

    if not turns:
        print("✗ no turns fall inside the session window — nothing to publish", file=sys.stderr)
        return 3

    if not args.dry_run:
        print("Private intake only. No raw archives, commits, or pull requests.", file=sys.stderr)
        return 2
    print(f"Validation only: {stats['kept']} turns. No files written.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
