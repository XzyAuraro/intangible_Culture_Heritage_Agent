#!/usr/bin/env python3
"""Warm the production CDN before a multi-device demonstration."""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]


def request(url: str, data: dict | None = None, timeout: float = 90) -> bytes:
    headers = {"User-Agent": "Palace-Roadshow-Warmup/1.0"}
    body = None
    if data is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
    with urlopen(Request(url, data=body, headers=headers), timeout=timeout) as response:
        return response.read()


def static_urls() -> list[str]:
    source = (ROOT / "sw.js").read_text(encoding="utf-8")
    paths = re.findall(r'"(\.\/[^" ]+)"', source)
    configured = {path.removeprefix("./") for path in paths if path != "./"}
    responsive = {
        path.relative_to(ROOT).as_posix()
        for pattern in ("assets/*-mobile.webp", "assets/**/*-mobile.webp", "assets/characters/*-thumb.webp")
        for path in ROOT.glob(pattern)
    }
    return sorted(configured | responsive)


def opening_turns() -> list[dict[str, str]]:
    data = json.loads((ROOT / "data/world_intro.json").read_text(encoding="utf-8"))
    turns = [
        {"speaker_id": "stackchan", "text": text}
        for text in data.get("opening", {}).get("lines", [])
        if isinstance(text, str) and text.strip()
    ]
    for line in data.get("encounter", {}).get("lines", []):
        speaker_id = line.get("character_id")
        text = line.get("text")
        if speaker_id and isinstance(text, str) and text.strip():
            turns.append({"speaker_id": speaker_id, "text": text})
        prompt = line.get("visitor_prompt") or {}
        acknowledgement = prompt.get("acknowledgement")
        if speaker_id and isinstance(acknowledgement, str) and acknowledgement.strip():
            turns.append({"speaker_id": speaker_id, "text": acknowledgement})
    unique: dict[tuple[str, str], dict[str, str]] = {}
    for turn in turns:
        unique[(turn["speaker_id"], turn["text"])] = turn
    return list(unique.values())


def warm(base_url: str, include_audio: bool) -> int:
    root = base_url.rstrip("/") + "/"
    failures = 0
    urls = static_urls()
    print(f"Warming {len(urls)} static assets from {root}")
    for index, path in enumerate(urls, 1):
        url = urljoin(root, path)
        try:
            body = request(url, timeout=90)
            print(f"[asset {index:02d}/{len(urls):02d}] {len(body):>9} bytes  {path}")
        except (HTTPError, URLError, TimeoutError) as error:
            failures += 1
            print(f"[asset {index:02d}/{len(urls):02d}] FAILED {path}: {error}", file=sys.stderr)

    if not include_audio:
        return failures

    turns = opening_turns()
    print(f"Warming {len(turns)} fixed opening audio lines")
    for index, turn in enumerate(turns, 1):
        try:
            payload = json.loads(request(
                urljoin(root, "api/world/tts"),
                {"turns": [turn]},
                timeout=90,
            ))
            audio_url = (payload.get("turns") or [{}])[0].get("audio_url")
            if not audio_url:
                raise RuntimeError(f"TTS returned no audio URL: {payload}")
            audio = request(urljoin(root, audio_url.lstrip("/")), timeout=90)
            print(f"[audio {index:02d}/{len(turns):02d}] {len(audio):>9} bytes  {turn['speaker_id']}")
        except (HTTPError, URLError, TimeoutError, ValueError, RuntimeError) as error:
            failures += 1
            print(f"[audio {index:02d}/{len(turns):02d}] FAILED {turn['speaker_id']}: {error}", file=sys.stderr)
        time.sleep(0.1)
    return failures


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True, help="Deployed site root URL")
    parser.add_argument("--skip-audio", action="store_true", help="Only warm static assets")
    args = parser.parse_args()
    failures = warm(args.base_url, include_audio=not args.skip_audio)
    print("Warmup complete." if not failures else f"Warmup finished with {failures} failures.")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
