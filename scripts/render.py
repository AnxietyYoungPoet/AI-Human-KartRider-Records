"""Validate the public index and regenerate its Markdown and CSV. Python 3 only."""

import argparse
from collections import Counter
import csv
from datetime import datetime, timedelta
import io
import json
from pathlib import Path
import re
from urllib.parse import urlencode


ROOT = Path(__file__).resolve().parents[1]
GAMES = ("跑跑卡丁车端游规则", "跑跑卡丁车官方竞速版（手游）", "跑跑卡丁车：漂移")
TRACK_PRIORITY = (
    "城镇高速公路", "矿山曲折滑坡", "城镇万里长城", "海盗绝壁海湾",
    "太空蜿蜒跑道", "工厂第五区", "沙漠旋转工地", "城镇公路", "城镇运河",
    "大城堡 秘密地下室",
)
VIDEO = re.compile(r"https://www\.bilibili\.com/video/BV[A-Za-z0-9]{10}/(?:\?p=[1-9]\d*)?")
SPACE = re.compile(r"https://space\.bilibili\.com/[1-9]\d*")
TIME = re.compile(r"(0|[1-9]\d*):([0-5]\d)\.(\d{2,3})")
FIELDS = (
    "game", "track", "kind", "time", "time_ms", "precision_ms", "kart", "setup",
    "speed", "mode", "runtime", "driver", "driver_bilibili", "uploader",
    "uploader_bilibili", "published_at", "video", "evidence", "video_at_seconds",
    "other_video", "note",
)


def validate(records):
    if not records:
        raise ValueError("Empty catalogue")
    seen = set()
    human_tracks = set()
    author_by_url = {}
    for record in records:
        if set(record) != set(FIELDS):
            raise ValueError(f"Unexpected fields in {record}")
        match = TIME.fullmatch(record["time"])
        if match is None:
            raise ValueError(f"Bad time in {record}")
        minutes, seconds, decimal = match.groups()
        if (int(minutes) * 60 + int(seconds)) * 1000 + int(decimal.ljust(3, "0")) != record["time_ms"]:
            raise ValueError(f"time_ms differs from display time in {record}")
        if record["precision_ms"] != (10 if len(decimal) == 2 else 1):
            raise ValueError(f"Bad source precision in {record}")
        if record["kind"] not in ("AI", "人类") or record["game"] not in GAMES:
            raise ValueError(f"Unknown category in {record}")
        setup = (record["setup"] or "").split("、")
        if setup[0] not in ("无改", "原版") or any(
            "改" in item and item != "无改" for item in setup
        ):
            raise ValueError(f"Vehicle must be documented as unmodified in {record}")
        if record["kind"] == "人类":
            group = (record["game"], record["track"])
            if group in human_tracks:
                raise ValueError(f"Only the fastest human result belongs in {group}")
            human_tracks.add(group)
        stamp = datetime.fromisoformat(record["published_at"])
        if stamp.utcoffset() != timedelta(hours=8) or len(record["published_at"]) != 25:
            raise ValueError(f"Expected complete UTC+08:00 timestamp in {record}")
        for field in ("video", "other_video"):
            if record[field] is not None and not VIDEO.fullmatch(record[field]):
                raise ValueError(f"Invalid video link in {record}")
        for field in ("uploader_bilibili", "driver_bilibili"):
            if record[field] is not None and not SPACE.fullmatch(record[field]):
                raise ValueError(f"Invalid profile link in {record}")
        if any(not record[field] for field in ("track", "video", "uploader", "uploader_bilibili", "evidence")):
            raise ValueError(f"Required field empty in {record}")
        old = author_by_url.setdefault(record["uploader_bilibili"], record["uploader"])
        if old != record["uploader"]:
            raise ValueError(f"Conflicting uploader display names for {record['uploader_bilibili']}")
        if record["video_at_seconds"] is not None and (type(record["video_at_seconds"]) is not int or record["video_at_seconds"] < 0):
            raise ValueError(f"Invalid video cue in {record}")
        key = (record["game"], record["track"], record["kind"], record["time_ms"], record["video"])
        if key in seen:
            raise ValueError(f"Duplicate record {key}")
        seen.add(key)


def cell(value):
    return str(value or "—").replace("|", "\\|").replace("\n", " ")


def link(label, url):
    label = re.sub(r"([_\[\]])", r"\\\1", cell(label))
    return f"[{label}]({url})"


def sort_key(record):
    track = record["track"]
    priority = TRACK_PRIORITY.index(track) if track in TRACK_PRIORITY else len(TRACK_PRIORITY)
    return (GAMES.index(record["game"]), priority, track,
            0 if record["kind"] == "AI" else 1, record["time_ms"], record["published_at"], record["video"])


def table_row(record, show_track):
    driver = record["driver"]
    if driver and record["driver_bilibili"]:
        driver = link(driver, record["driver_bilibili"])
    else:
        driver = cell(driver)
    context = " · ".join(cell(record[key]) for key in ("kart", "setup", "speed", "mode", "runtime") if record[key])
    video = record["video"]
    source = link("原视频", video)
    cue = record["video_at_seconds"]
    if cue:
        sep = "&" if "?" in video else "?"
        source += f" · {link(f'{cue // 60}:{cue % 60:02}', video + sep + urlencode({'t': cue}))}"
    if record["other_video"]:
        source += f" · {link('补充', record['other_video'])}"
    information = record["evidence"] + ("。 " + record["note"] if record["note"] else "")
    columns = [cell(record["track"])] if show_track else []
    columns += [
        record["kind"], f"**{record['time']}**", cell(context),
        driver, link(record["uploader"], record["uploader_bilibili"]),
        record["published_at"][:19].replace("T", " "), source, cell(information),
    ]
    return "| " + " | ".join(columns) + " |"


def table(records, show_track=False):
    columns = (["赛道"] if show_track else []) + ["类型", "成绩", "车辆与条件", "车手", "UP 主", "发布时间", "视频", "成绩依据"]
    lines = ["| " + " | ".join(columns) + " |", "| " + " | ".join(["---"] * len(columns)) + " |"]
    return "\n".join(lines + [table_row(record, show_track) for record in records])


def readme(records):
    counts = Counter(record["kind"] for record in records)
    ai_uploaders = len({record["uploader_bilibili"] for record in records if record["kind"] == "AI"})
    tracks = len({record["track"] for record in records})
    text = [
        "# AI-Human-KartRider-Records",
        "",
        "跑跑卡丁车 AI 与人类无改成绩索引。",
        "",
        f"从哔哩哔哩收录的 {len(records)} 条公开完赛成绩，覆盖 {tracks} 个赛道或正反向项目。"
        f"其中 {counts['AI']} 条 AI 成绩来自 {ai_uploaders} 位 UP 主，另有 {counts['人类']} 条人类成绩。",
        "",
        "[CSV 数据](data/records.csv) · [JSON 数据](data/records.json) · "
        "[纳入与核对口径](CONTRIBUTING.md) · [待核对线索](PENDING.md)",
        "",
        "只收录来源能确认车辆无改的常规驾驶成绩。人类在同一游戏、同一赛道及方向只保留已核对的最快一条。"
        "AI 保留多条。同赛道的车辆、飞宠、速度档、模式和运行环境仍可能不同，条件在表中注明。",
        "",
        "公开投稿可能有遗漏。欢迎提 [PR（MR）](https://github.com/AnxietyYoungPoet/AI-Human-KartRider-Records/pulls)"
        " 或 [Issue](https://github.com/AnxietyYoungPoet/AI-Human-KartRider-Records/issues/new/choose) 补充记录或纠错。",
        "",
        "发布时间是 B 站投稿时间（北京时间 UTC+08:00）。成绩保留来源精度，车手和 UP 主分别标注。"
        "「—」表示来源未明确。原视频、分 P 和时间跳转均指向 B 站。",
        "",
        "## 跑跑卡丁车端游规则",
        "",
        "包括可确认的官方客户端投稿、按端游规则进行的 KartSim 实验，以及未明确运行环境的来源。",
        "",
    ]
    pc = [record for record in records if record["game"] == GAMES[0]]
    for track in dict.fromkeys(record["track"] for record in pc):
        text.extend((f"### {track}", "", table([record for record in pc if record["track"] == track]), ""))
    for game in GAMES[1:]:
        matching = [record for record in records if record["game"] == game]
        if matching:
            text.extend((f"## {game}", "", table(matching, show_track=True), ""))
    return "\n".join(text)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Validate and detect stale generated files")
    args = parser.parse_args()
    records = json.loads((ROOT / "data/records.json").read_text(encoding="utf-8"))
    validate(records)
    records.sort(key=sort_key)
    csv_buffer = io.StringIO(newline="")
    csv_writer = csv.DictWriter(csv_buffer, fieldnames=FIELDS, lineterminator="\n")
    csv_writer.writeheader()
    csv_writer.writerows(records)
    files = {"README.md": readme(records), "data/records.csv": csv_buffer.getvalue()}
    for name, content in files.items():
        path = ROOT / name
        if args.check:
            if not path.exists() or path.read_text(encoding="utf-8") != content:
                raise SystemExit(f"{name} is stale, run python3 scripts/render.py")
        else:
            path.write_text(content, encoding="utf-8")
    print(f"Validated {len(records)} records")


if __name__ == "__main__":
    main()
