#!/usr/bin/env python3
"""Daily collector of fresh spatial (VR180 / 360 / 3D) YouTube videos.

Two sources feed the list:
  1. A fan of broad search queries (the "2026" trick), sorted by date.
  2. The uploads of every channel that has already posted a spatial video.
Every candidate is then checked against the video's own metadata, and only
spatial videos are kept. Standard library only, no dependencies.
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import vault  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "docs" / "data"
API = "https://www.googleapis.com/youtube/v3/"

RE_180_ANY = re.compile(
    r"vr\s*-?\s*180|180\s*°?\s*(vr|3d|degree|deg|stereo)|3d\s*180|180\s*度", re.I
)
RE_VR180_TITLE = re.compile(r"vr\s*-?\s*180", re.I)
RE_DURATION = re.compile(
    r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$"
)


class QuotaExceeded(Exception):
    pass


class YouTube:
    def __init__(self, key, search_budget, unit_budget):
        self.key = key
        self.search_left = search_budget
        self.units_left = unit_budget
        self.search_used = 0
        self.units_used = 0

    def _get(self, endpoint, params):
        query = dict(params)
        query["key"] = self.key
        url = API + endpoint + "?" + urllib.parse.urlencode(query)
        for attempt in range(4):
            try:
                with urllib.request.urlopen(url, timeout=30) as resp:
                    return json.load(resp)
            except urllib.error.HTTPError as err:
                body = err.read().decode("utf-8", "replace")
                try:
                    info = json.loads(body)["error"]
                    reason = (info.get("errors") or [{}])[0].get("reason", "")
                    message = info.get("message", "")
                except (ValueError, KeyError, IndexError):
                    reason, message = "", body[:200]
                if err.code in (403, 429) and re.search(
                    r"quota|ratelimit", reason + " " + message, re.I
                ):
                    raise QuotaExceeded(message)
                if err.code == 404:
                    return None
                if err.code >= 500 and attempt < 3:
                    time.sleep(2 ** attempt)
                    continue
                # Never print the URL: it carries the API key.
                raise RuntimeError(
                    f"{endpoint}: HTTP {err.code} {reason} {message}"
                ) from None
            except (urllib.error.URLError, TimeoutError) as err:
                if attempt < 3:
                    time.sleep(2 ** attempt)
                    continue
                raise RuntimeError(f"{endpoint}: network error {err}") from None

    def search(self, **params):
        if self.search_left <= 0:
            raise QuotaExceeded("search budget for this run is spent")
        self.search_left -= 1
        self.search_used += 1
        return self._get("search", params)

    def cheap(self, endpoint, **params):
        if self.units_left <= 0:
            raise QuotaExceeded("unit budget for this run is spent")
        self.units_left -= 1
        self.units_used += 1
        return self._get(endpoint, params)


def load(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def save(path, obj):
    path.write_text(
        json.dumps(obj, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def quota_day(dt):
    """Calendar date in Pacific time, where the API quota day rolls over."""
    try:
        from zoneinfo import ZoneInfo
        return dt.astimezone(ZoneInfo("America/Los_Angeles")).date().isoformat()
    except Exception:
        return (dt - timedelta(hours=8)).date().isoformat()


def duration_seconds(text):
    m = RE_DURATION.match(text or "")
    if not m:
        return 0
    d, h, mi, s = (int(x or 0) for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + s


def classify(item):
    """Return (kind, verified) for a spatial video, or (None, False)."""
    details = item.get("contentDetails", {})
    snippet = item.get("snippet", {})
    title = snippet.get("title", "")
    text = " ".join(
        [title, " ".join(snippet.get("tags", [])), snippet.get("description", "")[:600]]
    )
    is_3d = details.get("dimension") == "3d"
    if details.get("projection") == "360":
        return ("360 3D" if is_3d else "360"), True
    if is_3d:
        return ("VR180" if RE_180_ANY.search(text) else "3D"), True
    # YouTube does not always flag VR180 uploads. Keep the ones that say so
    # in the title, marked as unverified.
    if RE_VR180_TITLE.search(title):
        return "VR180", False
    return None, False


def build_jobs(cfg, now):
    words = {
        "year": str(now.year),
        "prev_year": str(now.year - 1),
        "month": now.strftime("%B"),
    }
    jobs = []
    for mode, key in (("3d", "queries_3d"), ("360", "queries_360"), ("text", "queries_text")):
        for raw in cfg.get(key, []):
            q = raw.format(**words)
            jobs.append({"q": q, "mode": mode, "label": f"{mode}:{q}"})
    return jobs


def run_searches(yt, jobs, published_after, max_pages, found, stats):
    """Page 1 of every query first, then deeper pages while budget lasts."""
    tokens = {}
    for page in range(max_pages):
        active = jobs if page == 0 else [j for j in jobs if tokens.get(j["label"])]
        if not active:
            break
        for job in active:
            params = {
                "part": "snippet",
                "type": "video",
                "order": "date",
                "maxResults": 50,
                "publishedAfter": published_after,
                "q": job["q"],
            }
            if job["mode"] == "3d":
                params["videoDimension"] = "3d"
            if page:
                params["pageToken"] = tokens[job["label"]]
            data = yt.search(**params) or {}
            tokens[job["label"]] = data.get("nextPageToken")
            st = stats.setdefault(
                job["label"], {"results": 0, "new": 0, "spatial": 0, "unique": 0}
            )
            for it in data.get("items", []):
                vid = it.get("id", {}).get("videoId")
                if vid:
                    st["results"] += 1
                    found.setdefault(vid, set()).add(job["label"])


def crawl_channels(yt, channels, published_after, known, limit, found, today):
    order = sorted(channels, key=lambda c: channels[c].get("checked", ""))
    cutoff = parse_iso(published_after)
    checked = 0
    for cid in order[:limit]:
        if not cid.startswith("UC"):
            continue
        data = yt.cheap(
            "playlistItems",
            part="contentDetails",
            playlistId="UU" + cid[2:],
            maxResults=20,
        )
        channels[cid]["checked"] = today
        checked += 1
        for it in (data or {}).get("items", []):
            cd = it.get("contentDetails", {})
            vid, at = cd.get("videoId"), cd.get("videoPublishedAt")
            if vid and at and vid not in known and parse_iso(at) >= cutoff:
                found.setdefault(vid, set()).add("channel")
    return checked


def fetch_videos(yt, ids, part):
    out = {}
    for i in range(0, len(ids), 50):
        data = yt.cheap("videos", part=part, id=",".join(ids[i : i + 50]), maxResults=50)
        for it in (data or {}).get("items", []):
            out[it["id"]] = it
    return out


def main():
    key = os.environ.get("YT_API_KEY", "").strip()
    if not key:
        sys.exit("YT_API_KEY is not set. Add it in Settings > Secrets > Actions.")

    pw = vault.password()
    cfg = load(ROOT / "config.json", {})
    # Queries and block lists are personal, so they live in the encrypted file.
    cfg.update(vault.load(ROOT / "private.json.enc", {}, pw))
    now = datetime.now(timezone.utc)
    today = now.strftime("%Y-%m-%d")

    state = load(DATA / "state.json", {})
    videos = vault.load(DATA / "videos.json.enc", [], pw)
    channels = vault.load(DATA / "channels.json.enc", {}, pw)
    seen = vault.load(DATA / "seen.json.enc", {}, pw)
    stats_file = vault.load(DATA / "stats.json.enc", {"runs": []}, pw)
    by_id = {v["id"]: v for v in videos}

    # The search quota resets at midnight Pacific time. Scheduled runs come in
    # two daily slots and GitHub may fire them many hours late, so a scheduled
    # run does nothing if a run already happened on the same Pacific day.
    if os.environ.get("SKIP_IF_RAN_TODAY") == "1" and state.get("last_run"):
        last = quota_day(parse_iso(state["last_run"]))
        if last == quota_day(now):
            print(f"already ran on {last} (Pacific), skipping this scheduled slot")
            return

    if state.get("last_run"):
        since = parse_iso(state["last_run"]) - timedelta(hours=cfg.get("overlap_hours", 48))
        since = max(since, now - timedelta(days=cfg.get("max_lookback_days", 14)))
    else:
        since = now - timedelta(days=cfg.get("first_run_lookback_days", 10))
    published_after = iso(since)

    yt = YouTube(key, cfg.get("search_budget", 90), cfg.get("unit_budget", 8000))
    jobs = build_jobs(cfg, now)
    found, stats, notes = {}, {}, []
    channels_checked = 0

    try:
        run_searches(
            yt, jobs, published_after, cfg.get("max_pages_per_query", 4), found, stats
        )
    except QuotaExceeded as err:
        notes.append(f"search stopped: {err}")

    try:
        known = set(by_id) | set(seen)
        channels_checked = crawl_channels(
            yt, channels, published_after, known,
            cfg.get("max_channels_per_run", 3000), found, today,
        )
    except QuotaExceeded as err:
        notes.append(f"channel crawl stopped: {err}")

    # Candidates already in the list only gain "found by" labels.
    for vid, labels in found.items():
        if vid in by_id:
            merged = set(by_id[vid].get("found", [])) | labels
            by_id[vid]["found"] = sorted(merged)

    fresh = [v for v in found if v not in by_id and v not in seen]
    for labels in (found[v] for v in fresh):
        for label in labels:
            if label in stats:
                stats[label]["new"] += 1

    blocked_ch = set(cfg.get("blocked_channels", []))
    blocked_words = [w.lower() for w in cfg.get("blocked_title_words", [])]
    min_dur = cfg.get("min_duration_sec", 60)
    added = 0
    by_kind = {}

    try:
        items = fetch_videos(yt, fresh, "snippet,contentDetails,statistics")
    except QuotaExceeded as err:
        notes.append(f"verification stopped: {err}")
        items = {}

    for vid in fresh:
        item = items.get(vid)
        if item is None:
            continue  # not checked this run, stays a candidate for the next one
        sn = item.get("snippet", {})
        kind, verified = classify(item)
        dur = duration_seconds(item.get("contentDetails", {}).get("duration"))
        live = sn.get("liveBroadcastContent", "none")
        title = sn.get("title", "")
        cid = sn.get("channelId", "")
        reject = (
            kind is None
            or live == "upcoming"
            or (live == "none" and dur < min_dur)
            or cid in blocked_ch
            or any(w in title.lower() for w in blocked_words)
        )
        if reject:
            seen[vid] = today
            continue
        labels = found[vid]
        by_id[vid] = {
            "id": vid,
            "title": title,
            "ch": cid,
            "chTitle": sn.get("channelTitle", ""),
            "at": sn.get("publishedAt", iso(now)),
            "kind": kind,
            "verified": verified,
            "dur": dur,
            "views": int(item.get("statistics", {}).get("viewCount", 0) or 0),
            "lang": sn.get("defaultAudioLanguage") or sn.get("defaultLanguage") or "",
            "found": sorted(labels),
            "added": today,
            "addedAt": iso(now),
        }
        added += 1
        by_kind[kind] = by_kind.get(kind, 0) + 1
        for label in labels:
            if label in stats:
                stats[label]["spatial"] += 1
                if len(labels) == 1:
                    stats[label]["unique"] += 1
        if verified and cid:
            ch = channels.setdefault(
                cid, {"title": "", "first": today, "count": 0, "checked": ""}
            )
            ch["title"] = sn.get("channelTitle", ch["title"])
            ch["count"] = ch.get("count", 0) + 1
            ch["last"] = today

    # Refresh view counts of recent videos: at discovery they are near zero.
    refreshed = 0
    try:
        edge = now - timedelta(days=cfg.get("refresh_views_days", 30))
        recent = [
            v["id"] for v in by_id.values()
            if v.get("added") != today and parse_iso(v["at"]) >= edge
        ]
        for vid, item in fetch_videos(yt, recent, "statistics").items():
            by_id[vid]["views"] = int(item.get("statistics", {}).get("viewCount", 0) or 0)
            refreshed += 1
    except QuotaExceeded as err:
        notes.append(f"view refresh stopped: {err}")

    keep_from = now - timedelta(days=cfg.get("retain_days", 180))
    rows = [
        v for v in by_id.values()
        if parse_iso(v["at"]) >= keep_from and v.get("ch") not in blocked_ch
    ]
    rows.sort(key=lambda v: v["at"], reverse=True)
    seen_edge = (now - timedelta(days=45)).strftime("%Y-%m-%d")
    seen = {k: d for k, d in seen.items() if d >= seen_edge}
    for cid in blocked_ch:
        channels.pop(cid, None)

    run = {
        "at": iso(now),
        "since": published_after,
        "searches": yt.search_used,
        "units": yt.units_used,
        "candidates": len(found),
        "added": added,
        "by_kind": by_kind,
        "channels": len(channels),
        "channels_checked": channels_checked,
        "views_refreshed": refreshed,
        "total": len(rows),
        "notes": notes,
        "queries": stats,
    }
    stats_file["runs"] = (stats_file.get("runs", []) + [run])[-60:]

    DATA.mkdir(parents=True, exist_ok=True)
    vault.save(DATA / "videos.json.enc", rows, pw)
    vault.save(DATA / "channels.json.enc", channels, pw)
    vault.save(DATA / "seen.json.enc", seen, pw)
    vault.save(DATA / "stats.json.enc", stats_file, pw)
    # The page drops these from its own "Hidden" list, so that list only holds
    # channels that are not in the permanent block list yet.
    vault.save(DATA / "blocked.json.enc", sorted(blocked_ch), pw)
    save(DATA / "state.json", {"last_run": iso(now)})

    print(
        f"since {published_after}: {len(found)} candidates, {added} added {by_kind}, "
        f"{len(rows)} in feed, {len(channels)} channels, "
        f"{yt.search_used} searches + {yt.units_used} units"
    )
    for note in notes:
        print("note:", note)


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as err:
        sys.exit(f"collector failed: {err}")
