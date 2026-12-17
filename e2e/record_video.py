"""Record the demo video from docs/DEMO_SCRIPT.md: python e2e/record_video.py [--url URL]

1. Fills the script's numbers from eval/results/latest.json.
2. Makes the voice-over offline with pyttsx3 (the system's built-in voice).
3. Drives the page with Playwright at 1920x1080, setting the ?demo=1 caption bar per scene and
   holding each scene until its narration ends.
4. Merges video and voice with FFmpeg, burns the narration as subtitles, and writes
   video/taint-recall-demo.mp4, video/thumbnail.png and a few check frames.

Without --url it records against a local replay-mode server (labelled as a recording).
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
import wave
from dataclasses import dataclass, field
from pathlib import Path

from playwright.sync_api import Page, expect, sync_playwright

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

from demo_check import URL, start_server

OUT = ROOT / "video"
WORK = OUT / "work"
SIZE = {"width": 1920, "height": 1080}
VIEW = {"width": 1372, "height": 772}
"""Recorded at this size, then scaled to 1920x1080 so the text reads 1.4 times larger."""
GAP = 0.7
"""Seconds of quiet after each scene's narration."""


@dataclass
class Scene:
    title: str
    caption: str = ""
    actions: list[str] = field(default_factory=list)
    say: str = ""
    audio: Path | None = None
    seconds: float = 0.0
    start: float = 0.0


def parse_script() -> list[Scene]:
    text = (ROOT / "docs" / "DEMO_SCRIPT.md").read_text("utf-8")
    scenes = []
    for block in re.split(r"^## ", text, flags=re.MULTILINE)[1:]:
        lines = block.strip().splitlines()
        scene = Scene(re.sub(r"\s*\(\d+:\d+\)$", "", lines[0]))
        for line in lines[1:]:
            key, _, value = line.partition(": ")
            if key == "Caption":
                scene.caption = value
            elif key == "Do":
                scene.actions.append(value)
            elif key == "Say":
                scene.say = value
        scenes.append(scene)
    return scenes


def fill_numbers(scenes: list[Scene]) -> None:
    latest = json.loads((ROOT / "eval" / "results" / "latest.json").read_text("utf-8"))
    systems = latest["systems"]

    def value(match: re.Match[str]) -> str:
        key = match.group(1)
        if key == "split_size":
            return str(systems["Taint Recall"]["scenarios"])
        system, _, metric = key.rpartition(".")
        return str(systems[system][metric])

    for scene in scenes:
        scene.say = re.sub(r"\{([^}]+)\}", value, scene.say)
        scene.caption = re.sub(r"\{([^}]+)\}", value, scene.caption)
    if latest["headline_split"] != "held_out":
        for scene in scenes:
            scene.caption = scene.caption.replace("Held-out", "Development")
            scene.say = scene.say.replace(
                "held-out scenarios with unseen seeds and wording",
                "development scenarios, which flatter the agent,",
            )


def make_voice(scenes: list[Scene]) -> None:
    import pyttsx3

    WORK.mkdir(parents=True, exist_ok=True)
    engine = pyttsx3.init()
    engine.setProperty("rate", 168)
    for i, scene in enumerate(scenes):
        scene.audio = WORK / f"say{i}.wav"
        engine.save_to_file(scene.say, str(scene.audio))
    engine.runAndWait()
    for scene in scenes:
        with wave.open(str(scene.audio)) as audio:
            scene.seconds = audio.getnframes() / audio.getframerate()


def act(page: Page, action: str) -> None:
    if action.startswith("open the live app"):
        return
    if action.startswith("select preset "):
        page.get_by_role("navigation").get_by_role("button", name="Investigate").click()
        page.get_by_label("Scenario").select_option(action.removeprefix("select preset "))
        page.wait_for_load_state("networkidle")
        page.evaluate("window.scrollTo(0, 0)")
    elif action == "click Investigate":
        page.get_by_role("button", name="Investigate", exact=True).last.click()
    elif action == "wait for the plan":
        expect(page.get_by_role("button", name="Apply plan")).to_be_visible(timeout=120_000)
    elif action.startswith("click graph node "):
        node = page.get_by_test_id("rf__node-" + action.removeprefix("click graph node "))
        node.scroll_into_view_if_needed()
        node.click()
    elif action in ("click Apply plan", "click Restore"):
        page.get_by_role("button", name=action.removeprefix("click ")).click()
        proof = page.get_by_text(re.compile("Plan applied|Restored")).last
        proof.evaluate("el => el.scrollIntoView({block: 'center'})")
    elif action.startswith("open tab "):
        page.evaluate("window.scrollTo(0, 0)")
        page.get_by_role("button", name=action.removeprefix("open tab "), exact=True).first.click()
    else:
        raise ValueError(f"Unknown action in the script: {action}")
    page.wait_for_timeout(400)


def record(scenes: list[Scene], url: str) -> tuple[Path, float]:
    """Drive the page, pacing each scene to its narration. Returns the video and its lead-in."""
    with sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context(
            viewport=VIEW, record_video_dir=str(WORK), record_video_size=VIEW
        )
        page = context.new_page()
        began = time.monotonic()
        page.goto(url + ("&" if "?" in url else "?") + "demo=1")
        page.wait_for_load_state("networkidle")
        lead_in = time.monotonic() - began
        for i, scene in enumerate(scenes):
            scene.start = time.monotonic() - began - lead_in
            page.evaluate("text => window.setCaption && window.setCaption(text)", scene.caption)
            for action in scene.actions:
                act(page, action)
            if i == 3:
                page.screenshot(path=OUT / "thumbnail.png")
            left = scene.start + scene.seconds + GAP - (time.monotonic() - began - lead_in)
            page.wait_for_timeout(max(left, 0) * 1000)
        video = Path(page.video.path())
        context.close()
        browser.close()
    return video, lead_in


def subtitles(scenes: list[Scene]) -> Path:
    """One cue per sentence, timed in proportion to its length within the scene's narration."""

    def stamp(t: float) -> str:
        ms = round(t * 1000)
        return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"

    cues, n = [], 0
    for scene in scenes:
        sentences = re.findall(r"[^.!?]+[.!?]", scene.say)
        total = sum(len(s) for s in sentences)
        t = scene.start
        for sentence in sentences:
            length = scene.seconds * len(sentence) / total
            n += 1
            cues.append(f"{n}\n{stamp(t)} --> {stamp(t + length)}\n{sentence.strip()}\n")
            t += length
    path = WORK / "narration.srt"
    path.write_text("\n".join(cues), "utf-8")
    return path


def merge(video: Path, lead_in: float, scenes: list[Scene]) -> Path:
    final = OUT / "taint-recall-demo.mp4"
    end = scenes[-1].start + scenes[-1].seconds + GAP + 0.5
    inputs = ["-ss", f"{lead_in:.2f}", "-i", str(video)]
    chains = []
    for i, scene in enumerate(scenes, start=1):
        inputs += ["-i", str(scene.audio)]
        delay = round(scene.start * 1000)
        chains.append(f"[{i}:a]adelay={delay}|{delay}[a{i}]")
    mix = "".join(f"[a{i}]" for i in range(1, len(scenes) + 1))
    style = (
        "FontName=Segoe UI,FontSize=9,MarginV=26,BorderStyle=3,Outline=4,Shadow=0,"
        "PrimaryColour=&H00FFFFFF,BackColour=&H10202020,OutlineColour=&H10202020"
    )
    graph = ";".join(
        [
            *chains,
            f"{mix}amix=inputs={len(scenes)}:normalize=0[a]",
            f"[0:v]scale=1920:1080:flags=lanczos,subtitles=narration.srt:force_style='{style}'[v]",
        ]
    )
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", *inputs, "-filter_complex", graph,
         "-map", "[v]", "-map", "[a]", "-t", f"{end:.2f}", "-r", "30",
         "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "160k", str(final)],
        check=True,
        cwd=WORK,
    )  # fmt: skip
    return final


def check(final: Path, scenes: list[Scene]) -> float:
    probe = ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0"]
    seconds = float(subprocess.check_output([*probe, str(final)], text=True))
    frames = OUT / "frames"
    frames.mkdir(exist_ok=True)
    for i in (3, 4, 5, 7):
        at = scenes[i].start + scenes[i].seconds * 0.8
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{at:.2f}", "-i", str(final),
             "-frames:v", "1", str(frames / f"scene{i + 1}.png")],
            check=True,
        )  # fmt: skip
    return seconds


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", help="The live app. Default: a local replay-mode server.")
    args = parser.parse_args()
    scenes = parse_script()
    fill_numbers(scenes)
    make_voice(scenes)
    server = None if args.url else start_server()
    try:
        video, lead_in = record(scenes, args.url or URL)
    finally:
        if server:
            server.terminate()
    subtitles(scenes)
    final = merge(video, lead_in, scenes)
    seconds = check(final, scenes)
    verdict = "in range" if 120 <= seconds <= 240 else "OUT OF RANGE"
    print(f"{final.relative_to(ROOT)}: {seconds // 60:.0f}:{seconds % 60:04.1f} ({verdict})")
    for scene in scenes:
        print(f"  {scene.start:6.1f}s  {scene.title}")
    return 0 if 120 <= seconds <= 240 else 1


if __name__ == "__main__":
    sys.exit(main())
