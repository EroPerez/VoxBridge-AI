"""Human-readable exports of encrypted meeting transcripts.

Exports are rendered only from an unlocked session and written to a user
chosen path; transcript contents never reach the terminal. Bilingual output
keeps the original and the translation of every segment. Subtitle timing
uses recorded segment timestamps; segments without timestamps are placed
after the previous cue with a duration estimated from the text length.
"""
from datetime import datetime, timezone

FORMATS = ("txt", "md", "srt", "vtt")
CHARS_PER_SECOND = 15.0
MIN_CUE_SECONDS = 2.0
MAX_CUE_SECONDS = 60.0


def format_session(session, fmt="txt", mono=False):
    """Render an unlocked history session as text, Markdown or subtitles."""
    if fmt not in FORMATS:
        raise ValueError("Unknown export format; choose one of: " + ", ".join(FORMATS))
    if not isinstance(session, dict):
        raise ValueError("Invalid meeting session")
    cues = _cues(session.get("segments") or [], mono)
    if fmt in ("srt", "vtt"):
        return _subtitles(cues, fmt)
    if fmt == "md":
        return _markdown(session, cues, mono)
    return _plaintext(session, cues, mono)


def _cues(segments, mono):
    rows = []
    for seg in segments:
        original = str(seg.get("original") or "").strip()
        translated = "" if mono else str(seg.get("translated") or "").strip()
        if not original and not translated:
            continue
        rows.append({"speaker": "You" if seg.get("channel") == 0 else "Them",
                     "original": original, "translated": translated,
                     "when": _parse_time(seg.get("time"))})
    base = next((row["when"] for row in rows if row["when"] is not None), None)
    if base is None:
        prev_end = 0.0
        for row in rows:
            row["start"] = prev_end
            row["end"] = prev_end + _estimate(row)
            prev_end = row["end"]
        return rows
    starts = {index: max(0.0, (row["when"] - base).total_seconds())
              for index, row in enumerate(rows) if row["when"] is not None}
    prev_end = 0.0
    for index, row in enumerate(rows):
        row["start"] = starts.get(index, prev_end)
        following = starts.get(index + 1)
        end = following if following is not None and following > row["start"] else None
        row["end"] = end if end is not None else row["start"] + _estimate(row)
        prev_end = row["end"]
    return rows


def _estimate(row):
    length = len(row["original"]) + len(row["translated"])
    return min(MAX_CUE_SECONDS, max(MIN_CUE_SECONDS, length / CHARS_PER_SECOND))


def _parse_time(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _stamp(seconds, separator=","):
    millis = max(0, int(round(seconds * 1000)))
    hours, rest = divmod(millis, 3600000)
    minutes, rest = divmod(rest, 60000)
    secs, millis = divmod(rest, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}{separator}{millis:03d}"


def _hms(seconds):
    total = max(0, int(seconds))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def _clock(value):
    if not isinstance(value, str) or not value:
        return ""
    try:
        return datetime.fromisoformat(value).strftime("%Y-%m-%d %H:%M:%S %Z").strip()
    except ValueError:
        return value


def _languages(session, mono):
    languages = f"{session.get('source', '?')} -> {session.get('target', '?')}"
    return languages + " (original text only)" if mono else languages


def _plaintext(session, cues, mono):
    lines = [f"VoxBridge meeting #{session.get('id', '?')}"]
    created = _clock(session.get("created"))
    if created:
        lines.append(f"Created: {created}")
    ended = _clock(session.get("ended"))
    if ended:
        lines.append(f"Ended: {ended}")
    lines.append(f"Languages: {_languages(session, mono)}")
    lines.append(f"Segments: {len(cues)}")
    lines.append("")
    for cue in cues:
        lines.append(f"[{_hms(cue['start'])}] {cue['speaker']}")
        if cue["original"]:
            lines.append(cue["original"])
        if cue["translated"] and cue["translated"] != cue["original"]:
            lines.append(cue["translated"])
        lines.append("")
    return "\n".join(lines).rstrip("\n") + "\n"


def _markdown(session, cues, mono):
    lines = [f"# VoxBridge meeting #{session.get('id', '?')}", ""]
    created = _clock(session.get("created"))
    if created:
        lines.append(f"- **Created:** {created}")
    ended = _clock(session.get("ended"))
    if ended:
        lines.append(f"- **Ended:** {ended}")
    lines.append(f"- **Languages:** {_languages(session, mono)}")
    lines.append(f"- **Segments:** {len(cues)}")
    lines.append("")
    for cue in cues:
        lines.append(f"## [{_hms(cue['start'])}] {cue['speaker']}")
        lines.append("")
        if cue["original"]:
            lines.extend([cue["original"], ""])
        if cue["translated"] and cue["translated"] != cue["original"]:
            lines.extend([f"*{cue['translated']}*", ""])
    return "\n".join(lines).rstrip("\n") + "\n"


def _subtitles(cues, fmt):
    separator = "." if fmt == "vtt" else ","
    blocks = ["WEBVTT\n"] if fmt == "vtt" else []
    for index, cue in enumerate(cues, 1):
        lines = [str(index),
                 f"{_stamp(cue['start'], separator)} --> {_stamp(cue['end'], separator)}"]
        if cue["original"]:
            lines.append(cue["original"])
        if cue["translated"] and cue["translated"] != cue["original"]:
            lines.append(cue["translated"])
        blocks.append("\n".join(lines) + "\n")
    return "\n".join(blocks)
