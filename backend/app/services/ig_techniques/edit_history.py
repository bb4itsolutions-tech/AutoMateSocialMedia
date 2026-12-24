"""Only successful IG uploads enter rotation and first-week retention learning."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
import json
import logging
import math
from pathlib import Path
from threading import RLock
from uuid import uuid4

from app.config import settings

log = logging.getLogger(__name__)
_lock = RLock()


def _file():
    return Path(settings.VIDEOS_DIR).resolve().parent / "ig_director_history.json"


def _read():
    try:
        return json.loads(_file().read_text(encoding="utf8"))
    except FileNotFoundError:
        return {}


def _write(records):
    path = _file()
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp = path.with_suffix(f".{uuid4().hex}.tmp")
    tmp.write_text(json.dumps(records,ensure_ascii=False),encoding="utf8")
    tmp.replace(path)


def recipe(plan):
    spec = plan.get("motion_design") or {}
    a = spec.get("analysis") or {}
    if not spec.get("scenes"):
        return None
    return dict(style=spec["style"], sequence=[s["effect"] for s in spec["scenes"]],
                fallback_shots=spec.get("fallback_shots", []),
                families=sorted({s.get("family",spec["style"]) for s in spec["scenes"]}),
                reference=spec.get("reference_id"), duration=round(a["duration"],2),
                activity=a.get("activity",{}).get("primary","unknown"),
                mood=a["music"].get("mood","unknown"), bpm=a["music"].get("bpm"),
                marks=[round(t,3) for t in spec["marks"]], palette=spec.get("palette"))


def save_studio(path, plan):
    item=recipe(plan)
    if item:
        Path(path).with_suffix(".director.json").write_text(json.dumps(item),encoding="utf8")


def remember(result, item=None, *, path=None):
    """Bookkeeping errors must never cause a second upload."""
    try:
        if path and Path(path).name.startswith("directed_"):
            sidecar = Path(path).with_suffix(".director.json")
            if sidecar.exists():
                item=json.loads(sidecar.read_text(encoding="utf8"))
        if not item or not result.get("youtube_id"):
            return
        with _lock:
            records=_read()
            records.setdefault(result["youtube_id"],dict(item,channel=result.get("channel_id"),
                              uploaded=datetime.now(timezone.utc).isoformat()))
            _write(records)
    except Exception:
        log.exception("Could not record IG edit after successful upload")


def history(channel=None):
    try:
        if not channel:
            meta = Path(settings.TOKENS_DIR)/"youtube_channels.json"
            if meta.is_file():
                channel=json.loads(meta.read_text(encoding="utf8")).get("ig",{}).get("channel_id")
        rows=list(_read().values())
        if not channel and rows:
            channel=rows[-1].get("channel")
        return [row for row in rows if row.get("channel")==channel][-400:]
    except (ValueError,TypeError,KeyError,OSError,AttributeError):
        log.warning("Edit history unavailable")
        return []


def retention_bias(rows, analysis):
    """Compare similar length, action and song mood. Shrink towards the cohort mean."""
    groups=defaultdict(list)
    for row in rows:
        measured=row.get("retention")
        if not measured or measured["engaged"]<50 or row.get("fallback_shots"):
            continue
        if abs(row["duration"]-analysis["duration"]) > max(2.,analysis["duration"]*.25):
            continue
        same_activity=row["activity"]==analysis["activity"]["primary"]
        same_mood=row["mood"]==analysis["music"]["mood"]
        if not (same_activity or same_mood):
            continue
        weight=(1. if same_activity and same_mood else .55)*min(2.,math.sqrt(measured["engaged"]/150))
        groups[row["style"]].append((min(150.,measured["percentage"]),weight))
    groups={k:v for k,v in groups.items() if len(v)>=3}
    if len(groups)<2:
        return {}
    total=[pair for group in groups.values() for pair in group]
    mean=sum(v*w for v,w in total)/sum(w for _,w in total)
    return {style:max(-.18,min(.18,sum((v-mean)*w for v,w in group)/(4+sum(w for _,w in group))*.019))
            for style,group in groups.items()}


def sync_retention(service, channel, stats, today=None):
    """Query a fixed seven-calendar-day window after actual publication, allowing reporting delay."""
    today=today or datetime.now(timezone.utc).date()
    updates={}
    remaining=25
    for vid,row in reversed(list(_read().items())):
        info=stats.get(vid,{})
        if not channel or row.get("channel")!=channel or "retention" in row or not info.get("published"):
            continue
        start=date.fromisoformat(info["published"][:10])
        end=start+timedelta(days=6)
        if today<end+timedelta(days=3) or today>start+timedelta(days=90):
            continue
        if row.get("last_query")==today.isoformat() or remaining<=0:
            continue
        remaining-=1
        report=service.reports().query(ids="channel==MINE",filters="video=="+vid,
            startDate=start.isoformat(),endDate=end.isoformat(),
            metrics="engagedViews,averageViewPercentage,averageViewDuration").execute()
        updates[vid]={"last_query":today.isoformat()}
        if report.get("rows"):
            values=dict(zip([x["name"] for x in report["columnHeaders"]],report["rows"][0]))
            if all(values.get(k) is not None for k in ("engagedViews","averageViewPercentage","averageViewDuration")):
                updates[vid]["retention"]=dict(engaged=int(values["engagedViews"]),
                    percentage=float(values["averageViewPercentage"]),seconds=float(values["averageViewDuration"]),
                    start=start.isoformat(),end=end.isoformat())
    if updates:
        with _lock:
            records=_read()
            for vid, change in updates.items():
                if vid in records:
                    records[vid].update(change)
            _write(records)
    return sum("retention" in values for values in updates.values())
