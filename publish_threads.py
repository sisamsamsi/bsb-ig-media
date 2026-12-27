import json
import os
import pathlib
import re
import sys
import time
from datetime import datetime, timezone

import requests

ROOT = pathlib.Path(__file__).resolve().parent
SCHEDULE_PATH = ROOT / "threads_schedule.json"
STATE_PATH = ROOT / "threads_state.json"
GRAPH_BASE = "https://graph.threads.net/v1.0"


def load_json(path: pathlib.Path, default):
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return default


def save_state(state: dict) -> None:
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def parse_utc(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(timezone.utc)


def sanitize_topic_tag(tag: str) -> str:
    cleaned = re.sub(r"[.&]+", " ", tag or "").strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned[:50].strip()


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
        res = api_get(creation_id, {"fields": "status,error_message", "access_token": token})
        status = res.get("status")
        if status == "FINISHED":
            return
        if status in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Container {creation_id} gagal: {res}")
        time.sleep(5)
    raise TimeoutError(f"Container {creation_id} belum selesai setelah {max_wait}s")


def build_container_payload(item: dict, token: str, raw_base: str) -> tuple[dict, int]:
    media_type = item["media_type"].upper()
    text = (item.get("text") or "").strip()
    if len(text) > 500:
        raise ValueError(f"Teks Threads melebihi 500 karakter ({len(text)}) pada {item['id']}")

    payload = {"media_type": media_type, "text": text, "access_token": token}

    topic_tag = sanitize_topic_tag(item.get("topic_tag", ""))
    if topic_tag:
        payload["topic_tag"] = topic_tag

    if item.get("is_made_with_ai"):
        payload["is_made_with_ai"] = "true"

    if media_type == "TEXT":
        return payload, 30
    if media_type == "IMAGE":
        payload["image_url"] = f"{raw_base}/{item['file']}"
        return payload, 60
    if media_type == "VIDEO":
        payload["video_url"] = f"{raw_base}/{item['file']}"
        return payload, 240
    raise ValueError(f"media_type tidak didukung: {media_type}")


def delete_repo_media(item: dict) -> bool:
    if not item.get("auto_delete", True) or not item.get("file"):
        return False
    path = ROOT / item["file"]
    if path.exists():
        path.unlink()
        print(f"  deleted media: {item['file']}")
        return True
    return False


def publish_item(item: dict, user_id: str, token: str, raw_base: str) -> dict:
    payload, max_wait = build_container_payload(item, token, raw_base)
    created = api_post(f"{user_id}/threads", payload)
    creation_id = created["id"]
    print(f"  container={creation_id} type={payload['media_type']}")

    wait_container(creation_id, token, max_wait)
    published = api_post(f"{user_id}/threads_publish", {"creation_id": creation_id, "access_token": token})
    media_id = published["id"]

    permalink = ""
    try:
        info = api_get(media_id, {"fields": "permalink", "access_token": token})
        permalink = info.get("permalink", "")
    except Exception as exc:
        print(f"  warn permalink: {exc}")

    reply_id = ""
    reply_text = (item.get("self_reply") or "").strip()
    if reply_text:
        try:
            time.sleep(2)
            r_created = api_post(
                f"{user_id}/threads",
                {
                    "media_type": "TEXT",
                    "text": reply_text[:500],
                    "reply_to_id": media_id,
                    "access_token": token,
                },
            )
            r_cid = r_created["id"]
            wait_container(r_cid, token, 30)
            r_pub = api_post(f"{user_id}/threads_publish", {"creation_id": r_cid, "access_token": token})
            reply_id = r_pub.get("id", "")
        except Exception as exc:
            print(f"  warn self_reply: {exc}")

    deleted = delete_repo_media(item)

    return {
        "media_id": media_id,
        "media_type": payload["media_type"],
        "topic_tag": payload.get("topic_tag", ""),
        "permalink": permalink,
        "self_reply_id": reply_id,
        "media_deleted": deleted,
        "published_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def self_test() -> None:
    assert sanitize_topic_tag("Kehidupan.Sehari-hari & Santai") == "Kehidupan Sehari-hari Santai"
    assert len(sanitize_topic_tag("a" * 80)) == 50
    sample = {
        "id": "t_img",
        "media_type": "IMAGE",
        "file": "media/threads/foto/test.jpg",
        "text": "halo dunia",
        "topic_tag": "Kehidupan Sehari-hari",
        "is_made_with_ai": True,
    }
    p, wait = build_container_payload(sample, "TOK", "https://example.com/repo")
    assert p["image_url"] == "https://example.com/repo/media/threads/foto/test.jpg"
    assert p["is_made_with_ai"] == "true"
    assert p["topic_tag"] == "Kehidupan Sehari-hari"
    assert wait == 60
    assert parse_utc("2026-12-28T01:30:00Z").hour == 1
    print("SELF_TEST_OK")


def main():
    if "--self-test" in sys.argv:
        self_test()
        return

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
            if st != "DONE" and it.get("file"):
                path = ROOT / it["file"]
                assert path.exists(), f"Missing file: {path}"
            build_container_payload(it, "DRYRUN", raw_base)
            ai_flag = "AI" if it.get("is_made_with_ai") else "--"
            print(f"  [{st}] {it['publish_at_utc']} | {it['media_type']:<6} | {ai_flag} | {it['id']} -> {it.get('file', 'TEXT')} | tag={sanitize_topic_tag(it.get('topic_tag', ''))}")
        return

    if not due:
        print("Tidak ada postingan Threads yang jatuh tempo saat ini.")
        return

    user_id = os.environ["THREADS_USER_ID"]
    token = os.environ["THREADS_ACCESS_TOKEN"]

    for it in due:
        print(f"PUBLISHING {it['id']} ({it['media_type']}) ...")
        res = publish_item(it, user_id, token, raw_base)
        state[it["id"]] = res
        save_state(state)
        print(f"  OK media_id={res['media_id']} permalink={res['permalink']}")


if __name__ == "__main__":
    main()
