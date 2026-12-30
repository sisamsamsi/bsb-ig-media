import json
import os
import pathlib
import sys
import tempfile
import time
from datetime import datetime, timezone

import requests

from story_card import render_story_card

ROOT = pathlib.Path(__file__).resolve().parent
SCHEDULE_PATH = ROOT / "schedule.json"
STATE_PATH = ROOT / "state.json"
LOCAL_CONFIG_PATH = ROOT.parent / "ig_config.json"
STORIES_DIR = "media/stories"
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


def resolve_credentials() -> tuple[str, str]:
    uid = os.environ.get("IG_USER_ID", "").strip()
    tok = os.environ.get("IG_ACCESS_TOKEN", "").strip()
    if uid and tok:
        return uid, tok
    if LOCAL_CONFIG_PATH.exists():
        cfg = load_json(LOCAL_CONFIG_PATH, {})
        uid = uid or str(cfg.get("ig_user_id", "")).strip()
        tok = tok or str(cfg.get("access_token", "")).strip()
    if not uid or not tok:
        raise RuntimeError("IG_USER_ID / IG_ACCESS_TOKEN tidak ditemukan di env maupun ../ig_config.json")
    return uid, tok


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


def story_rel_path(item: dict) -> str:
    if item.get("story_file"):
        return item["story_file"]
    if item["media_type"] == "REELS":
        return item["file"]
    return f"{STORIES_DIR}/{item['id']}.jpg"


def prepare_story_file(item: dict, force: bool = False) -> pathlib.Path | None:
    if not item.get("auto_story", True):
        return None
    if item["media_type"] == "REELS" or item.get("story_file"):
        return None
    rel = story_rel_path(item)
    out = ROOT / rel
    if out.exists() and not force:
        return out
    src_rel = item["files"][0] if item["media_type"] == "CAROUSEL" else item["file"]
    src = ROOT / src_rel
    if not src.exists():
        raise FileNotFoundError(f"Sumber gambar Story tidak ditemukan: {src}")
    badge = (
        f"CAROUSEL {len(item['files'])} SLIDE  ·  @belum.sempat.bilang"
        if item["media_type"] == "CAROUSEL"
        else "POST BARU  ·  @belum.sempat.bilang"
    )
    prompt = item.get("story_prompt") or item.get("starter_comment") or ""
    render_story_card(src, out, badge_text=badge, prompt_text=prompt)
    print(f"  prepared story card: {rel}")
    return out


def build_story_payload(item: dict, token: str, raw_base: str) -> tuple[dict, int, str]:
    rel = story_rel_path(item)
    url = f"{raw_base}/{rel}"
    payload = {"media_type": "STORIES", "access_token": token}
    if item["media_type"] == "REELS":
        payload["video_url"] = url
        return payload, 240, rel
    payload["image_url"] = url
    return payload, 60, rel


def cleanup_story_file(item: dict, rel: str) -> bool:
    if item.get("keep_story_file") or not rel.startswith(f"{STORIES_DIR}/"):
        return False
    p = ROOT / rel
    if p.exists():
        p.unlink()
        print(f"  cleaned story card: {rel}")
        return True
    return False


def publish_story(item: dict, ig_user_id: str, token: str, raw_base: str) -> dict:
    payload, max_wait, rel = build_story_payload(item, token, raw_base)
    if not (ROOT / rel).exists():
        raise FileNotFoundError(f"File Story belum siap di repo: {rel} (jalankan --prepare-stories & push dulu)")
    created = api_post(f"{ig_user_id}/media", payload)
    cid = created["id"]
    print(f"  story container={cid} file={rel}")
    wait_container(cid, token, max_wait)
    published = api_post(f"{ig_user_id}/media_publish", {"creation_id": cid, "access_token": token})
    story_id = published["id"]
    cleaned = cleanup_story_file(item, rel)
    return {
        "story_media_id": story_id,
        "story_file": rel,
        "story_cleaned": cleaned,
        "story_published_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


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

    result = {
        "media_id": media_id,
        "media_type": media_type,
        "permalink": permalink,
        "starter_comment_id": starter_id,
        "published_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }

    # Auto-post companion Instagram Story (never fail feed publish on story error)
    if item.get("auto_story", True):
        try:
            time.sleep(3)
            story_res = publish_story(item, ig_user_id, token, raw_base)
            result.update(story_res)
            print(f"  OK story_id={story_res['story_media_id']}")
        except Exception as exc:
            result["story_error"] = str(exc)
            print(f"  warn auto_story: {exc}")

    return result


def self_test() -> None:
    from PIL import Image

    sample_img = {
        "id": "test_img",
        "media_type": "IMAGE",
        "file": "media/images/2027-01-19.jpg",
        "starter_comment": "Terakhir kali ngobrol paling lama sama sahabatmu berapa jam?",
    }
    sample_reel = {
        "id": "test_reel",
        "media_type": "REELS",
        "file": "media/reels/2026-12-23-capek-ngobrol.mp4",
    }
    p_img, w_img, r_img = build_story_payload(sample_img, "TOK", "https://example.com/repo")
    assert p_img["media_type"] == "STORIES" and p_img["image_url"].endswith("/media/stories/test_img.jpg")
    assert w_img == 60 and r_img == "media/stories/test_img.jpg"

    p_reel, w_reel, r_reel = build_story_payload(sample_reel, "TOK", "https://example.com/repo")
    assert p_reel["media_type"] == "STORIES" and p_reel["video_url"].endswith("/media/reels/2026-12-23-capek-ngobrol.mp4")
    assert w_reel == 240 and r_reel == "media/reels/2026-12-23-capek-ngobrol.mp4"

    # Test Story card rendering on all 3 brand themes (light, dark, terracotta)
    samples = [
        ("media/images/2027-01-19.jpg", "POST BARU  ·  @belum.sempat.bilang"),
        ("media/images/2027-01-17.jpg", "POST BARU  ·  @belum.sempat.bilang"),
        ("media/images/2027-01-18.jpg", "CAROUSEL 5 SLIDE  ·  @belum.sempat.bilang"),
    ]
    with tempfile.TemporaryDirectory() as td:
        for idx, (rel, badge) in enumerate(samples):
            src = ROOT / rel
            if not src.exists():
                continue
            out = pathlib.Path(td) / f"story_{idx}.jpg"
            render_story_card(src, out, badge_text=badge, prompt_text=sample_img["starter_comment"])
            with Image.open(out) as im:
                assert im.size == (1080, 1920) and im.format == "JPEG", f"Invalid story output: {im.size} {im.format}"
    print("SELF_TEST_OK")


def main():
    if "--self-test" in sys.argv:
        self_test()
        return

    dry_run = "--dry-run" in sys.argv
    prepare_stories = "--prepare-stories" in sys.argv
    story_only_id = None
    if "--story-only" in sys.argv:
        idx = sys.argv.index("--story-only")
        if idx + 1 >= len(sys.argv):
            raise SystemExit("Gunakan: python publish_ig.py --story-only <item_id>")
        story_only_id = sys.argv[idx + 1]

    schedule = load_json(SCHEDULE_PATH, {})
    raw_base = schedule["raw_base_url"].rstrip("/")
    items = schedule.get("items", [])
    state = load_json(STATE_PATH, {})
    now = datetime.now(timezone.utc)

    if prepare_stories:
        created = 0
        for it in items:
            if it["id"] in state:
                continue
            if it.get("auto_story", True) and it["media_type"] in ("IMAGE", "CAROUSEL") and not it.get("story_file"):
                out = ROOT / story_rel_path(it)
                existed = out.exists()
                prepare_story_file(it)
                if not existed and out.exists():
                    created += 1
        print(f"Story cards siap. Baru dibuat: {created}")
        return

    if story_only_id:
        matches = [it for it in items if it["id"] == story_only_id]
        if not matches:
            raise SystemExit(f"Item tidak ditemukan di schedule.json: {story_only_id}")
        it = matches[0]
        ig_user_id, token = resolve_credentials()
        print(f"PUBLISHING STORY ONLY {it['id']} ({it['media_type']}) ...")
        sres = publish_story(it, ig_user_id, token, raw_base)
        entry = state.setdefault(it["id"], {"media_type": it["media_type"]})
        entry.update(sres)
        entry.pop("story_error", None)
        save_state(state)
        print(f"  OK story_media_id={sres['story_media_id']}")
        return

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
            story_flag = "+STORY" if it.get("auto_story", True) else "no-story"
            if st != "DONE" and it.get("auto_story", True):
                s_rel = story_rel_path(it)
                if not (ROOT / s_rel).exists():
                    story_flag += "(need-prep)"
            print(f"  [{st}] {it['publish_at_utc']} | {it['media_type']:<8} | {story_flag:<17} | {it['id']} -> {label}")
        return

    if not due:
        print("Tidak ada postingan yang jatuh tempo saat ini.")
        return

    ig_user_id, token = resolve_credentials()

    for it in due:
        print(f"PUBLISHING {it['id']} ({it['media_type']}) ...")
        res = publish_item(it, ig_user_id, token, raw_base)
        state[it["id"]] = res
        save_state(state)
        print(f"  OK media_id={res['media_id']} permalink={res['permalink']} story={res.get('story_media_id') or '-'}")


if __name__ == "__main__":
    main()
