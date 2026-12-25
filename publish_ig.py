import json
import os
import pathlib
import sys
import time
from datetime import datetime, timezone

import requests

ROOT = pathlib.Path(__file__).resolve().parent
SCHEDULE_PATH = ROOT / "schedule.json"
STATE_PATH = ROOT / "state.json"
GRAPH_VER = os.environ.get("IG_GRAPH_VERSION", "v27.0")
GRAPH_BASE = f"https://graph.facebook.com/{GRAPH_VER}"


def load_json(path: pathlib.Path, default):
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return default


def save_state(state: dict) -> None:
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def parse_utc(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(timezone.utc)


def api_post(path: str, data: dict) -> dict:
    r = requests.post(f"{GRAPH_BASE}/{path}", data=data, timeout=60)
    body = r.json() if r.content else {}
    if not r.ok or "error" in body:
        raise RuntimeError(f"POST {path} failed ({r.status_code}): {body.get('error', r.text)}")
    return body


def api_get(path: str, params: dict) -> dict:
    r = requests.get(f"{GRAPH_BASE}/{path}", params=params, timeout=30)
    body = r.json() if r.content else {}
    if not r.ok or "error" in body:
        raise RuntimeError(f"GET {path} failed ({r.status_code}): {body.get('error', r.text)}")
    return body


def wait_container(creation_id: str, token: str, max_wait: int) -> None:
    deadline = time.time() + max_wait
    while time.time() < deadline:
        res = api_get(creation_id, {"fields": "status_code,status", "access_token": token})
        code = res.get("status_code")
        if code == "FINISHED":
            return
        if code in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Container {creation_id} gagal: {res}")
        time.sleep(5)
    raise TimeoutError(f"Container {creation_id} belum selesai setelah {max_wait}s")


def publish_item(item: dict, ig_user_id: str, token: str, raw_base: str) -> dict:
    media_type = item["media_type"]
    if media_type == "CAROUSEL":
        child_ids = []
        for f in item["files"]:
            child_url = f"{raw_base}/{f}"
            created_child = api_post(
                f"{ig_user_id}/media",
                {"image_url": child_url, "is_carousel_item": "true", "access_token": token},
            )
            cid = created_child["id"]
            print(f"  carousel_item={cid} url={child_url}")
            wait_container(cid, token, 45)
            child_ids.append(cid)
        created = api_post(
            f"{ig_user_id}/media",
            {
                "media_type": "CAROUSEL",
                "children": ",".join(child_ids),
                "caption": item["caption"],
                "access_token": token,
            },
        )
        creation_id = created["id"]
        print(f"  container={creation_id} type=CAROUSEL slides={len(child_ids)}")
        max_wait = 60
    else:
        url = f"{raw_base}/{item['file']}"
        payload = {"caption": item["caption"], "access_token": token}
        if media_type == "IMAGE":
            payload["image_url"] = url
            max_wait = 45
        elif media_type == "REELS":
            payload["media_type"] = "REELS"
            payload["video_url"] = url
            payload["share_to_feed"] = "true"
            max_wait = 240
        else:
            raise ValueError(f"media_type tidak didukung: {media_type}")

        created = api_post(f"{ig_user_id}/media", payload)
        creation_id = created["id"]
        print(f"  container={creation_id} type={media_type} url={url}")

    wait_container(creation_id, token, max_wait)
    published = api_post(
        f"{ig_user_id}/media_publish",
        {"creation_id": creation_id, "access_token": token},
    )
    media_id = published["id"]

    # Fetch permalink & optionally post starter comment (never fail publish on comment error)
    permalink = ""
    try:
        info = api_get(media_id, {"fields": "permalink", "access_token": token})
        permalink = info.get("permalink", "")
    except Exception as exc:
        print(f"  warn permalink: {exc}")

    starter_id = ""
    if item.get("starter_comment"):
        try:
            c = api_post(
                f"{media_id}/comments",
                {"message": item["starter_comment"], "access_token": token},
            )
            starter_id = c.get("id", "")
        except Exception as exc:
            print(f"  warn starter comment: {exc}")

    return {
        "media_id": media_id,
        "media_type": media_type,
        "permalink": permalink,
        "starter_comment_id": starter_id,
        "published_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def main():
    dry_run = "--dry-run" in sys.argv
    schedule = load_json(SCHEDULE_PATH, {})
    raw_base = schedule["raw_base_url"].rstrip("/")
    items = schedule.get("items", [])
    state = load_json(STATE_PATH, {})
    now = datetime.now(timezone.utc)

    due = [it for it in items if it["id"] not in state and parse_utc(it["publish_at_utc"]) <= now]
    pending = [it for it in items if it["id"] not in state and parse_utc(it["publish_at_utc"]) > now]

    print(f"Now UTC: {now.strftime('%Y-%m-%dT%H:%M:%SZ')} | due={len(due)} | pending={len(pending)} | done={len(state)}")
    if dry_run:
        for it in items:
            st = "DONE" if it["id"] in state else ("DUE" if parse_utc(it["publish_at_utc"]) <= now else "WAIT")
            if it["media_type"] == "CAROUSEL":
                for f in it["files"]:
                    path = ROOT / f
                    assert path.exists(), f"Missing file: {path}"
                label = f"{len(it['files'])} slides ({it['files'][0]}..)"
            else:
                path = ROOT / it["file"]
                assert path.exists(), f"Missing file: {path}"
                label = it["file"]
            print(f"  [{st}] {it['publish_at_utc']} | {it['media_type']:<8} | {it['id']} -> {label}")
        return

    if not due:
        print("Tidak ada postingan yang jatuh tempo saat ini.")
        return

    ig_user_id = os.environ["IG_USER_ID"]
    token = os.environ["IG_ACCESS_TOKEN"]

    for it in due:
        print(f"PUBLISHING {it['id']} ({it['media_type']}) ...")
        res = publish_item(it, ig_user_id, token, raw_base)
        state[it["id"]] = res
        save_state(state)
        print(f"  OK media_id={res['media_id']} permalink={res['permalink']}")


if __name__ == "__main__":
    main()
