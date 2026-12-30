import argparse
import hashlib
import json
import os
import pathlib
import re
import sys
import time
from datetime import datetime, timezone

import requests

ROOT = pathlib.Path(__file__).resolve().parent
IG_STATE_PATH = ROOT / "state.json"
THREADS_STATE_PATH = ROOT / "threads_state.json"
ENGAGE_STATE_PATH = ROOT / "engage_state.json"
IG_LOCAL_CONFIG = ROOT.parent / "ig_config.json"
THREADS_LOCAL_CONFIG = ROOT.parent / "threads_config.json"

IG_GRAPH_VER = os.environ.get("IG_GRAPH_VERSION", "v27.0")
IG_BASE = f"https://graph.facebook.com/{IG_GRAPH_VER}"
THREADS_BASE = "https://graph.threads.net/v1.0"
SESSION = requests.Session()

SPAM_PATTERNS = re.compile(
    r"(https?://|www\.|wa\.me|t\.me|slot\s*gacor|judol|judi\s*online|cek\s*bio|"
    r"open\s*bo|pinjol|dm\s*for\s*promo|promo\s*murah|jual\s*followers|beli\s*followers|"
    r"follback\s*kak|follow\s*back)",
    re.IGNORECASE,
)

SKIP_PATTERNS = re.compile(
    r"\b(mutualan|follback|folback|fb\s*kak|saling\s*follow)\b",
    re.IGNORECASE,
)

SENSITIVE_PATTERNS = re.compile(
    r"(bunuh\s*diri|akhiri\s*hidup|self\s*harm|nyakitin\s*diri|depresi\s*berat|"
    r"meninggal|wafat|berduka|kdrt|cerai|digugat|sakit\s*parah|masuk\s*igd|operasi)",
    re.IGNORECASE,
)

TOPIC_REPLIES = [
    (
        re.compile(r"\b(assalam\w*|aslam\w*|salam\s*kenal)\b", re.IGNORECASE),
        [
            "waalaikumsalam, makasih udah mampir ya",
            "waalaikumsalam, salam kenal juga ya",
        ],
    ),
    (
        re.compile(r"\b(semoga\s+(sehat|dilimpahkan|lancar|berkah)|rezeki|rizki|a+mi+n)\b", re.IGNORECASE),
        [
            "aamiin, makasih banyak doanya ya, semoga sehat selalu juga",
            "aamiin ya rabbal alamin, makasih banyak udah mampir dan doain",
        ],
    ),
    (
        re.compile(r"\b(makasih|terima\s*kasih|terimakasih|thank\w*|thx|tq)\b", re.IGNORECASE),
        [
            "sama-sama, makasih juga udah mampir ya",
            "sama-sama ya, semoga harimu lancar hari ini",
        ],
    ),
    (
        re.compile(r"\b(halo+|hello+|hai+|hi+)\b", re.IGNORECASE),
        [
            "halo juga, makasih udah mampir ya",
            "halo, semoga harimu lagi enak hari ini ya",
        ],
    ),
    (
        re.compile(r"\b(mau+|ikutan|prompt\w*|spill|prak|praktek|coba\s*ah)\b", re.IGNORECASE),
        [
            "siap, dicoba aja ya, semoga hasilnya cocok",
            "gas dicoba ya, makasih udah mampir",
        ],
    ),
    (
        re.compile(r"\b(relate\w*|relatable|bener\s*banget|setuju|absen|hadir|tim\s+\w+)\b", re.IGNORECASE),
        [
            "tos dulu, ternyata banyak yang ngerasain hal sama ya",
            "seneng ternyata nggak sendirian ngerasain gini",
        ],
    ),
    (
        re.compile(r"\b(tidur|begadang|melek|insomnia|ngantuk|subuh|alarm)\b", re.IGNORECASE),
        [
            "niat lima menit biasanya malah bablas terus ya",
            "sama banget, giliran mata perih malah makin susah merem",
            "semoga malam ini bisa tidur lebih cepat ya",
        ],
    ),
    (
        re.compile(r"\b(capek|lelah|burnout|baterai|energi|kerja|lembur|kantor|senin|rebahan)\b", re.IGNORECASE),
        [
            "pelan-pelan dulu hari ini, istirahat bentar juga perlu",
            "bener banget, capeknya sering baru kerasa pas udah sampai rumah",
            "semoga habis ini bisa napas agak lega ya",
        ],
    ),
    (
        re.compile(r"\b(gaji|gajian|saldo|tagihan|duit|uang|nabung|belanja|keranjang|tanggal\s*tua)\b", re.IGNORECASE),
        [
            "rasanya baru masuk pagi, sorenya udah kepotong duluan ya",
            "beneran, tagihan kayak udah antri paling depan",
            "semoga bulan depan lebih lega ya",
        ],
    ),
    (
        re.compile(r"\b(ibu|mama|mamah|emak|ayah|bapak|orang\s*tua|keluarga)\b", re.IGNORECASE),
        [
            "hal-hal kecil soal keluarga emang paling gampang bikin kangen ya",
            "semoga sehat terus ya buat kamu dan keluarga di rumah",
        ],
    ),
    (
        re.compile(r"\b(chat|balas|dibalas|wa|whatsapp|sindir|ngobrol|introvert)\b", re.IGNORECASE),
        [
            "kadang emang lebih enak diam dulu sampai tenaganya balik",
            "hemat energi kadang memang pilihan paling tenang ya",
        ],
    ),
    (
        re.compile(r"\b(hujan|jemuran|cucian|terserah|menu|kopi|kafe|libur)\b", re.IGNORECASE),
        [
            "relate banget, apalagi pas jadwal lagi padat-padatnya",
            "persis banget, kejadian yang hampir tiap minggu terulang",
        ],
    ),
]

DEFAULT_REPLIES = [
    "makasih udah mampir ya",
    "siap, makasih udah komen di sini ya",
    "haha makasih udah mampir ya, semoga harimu lancar",
]


def load_json(path: pathlib.Path, default):
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return default


def save_json(path: pathlib.Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def resolve_ig_creds() -> tuple[str, str] | None:
    uid = os.environ.get("IG_USER_ID", "").strip()
    tok = os.environ.get("IG_ACCESS_TOKEN", "").strip()
    if (not uid or not tok) and IG_LOCAL_CONFIG.exists():
        cfg = load_json(IG_LOCAL_CONFIG, {})
        uid = uid or str(cfg.get("ig_user_id", "")).strip()
        tok = tok or str(cfg.get("access_token", "")).strip()
    if uid and tok:
        return uid, tok
    return None


def resolve_threads_creds() -> tuple[str, str] | None:
    uid = os.environ.get("THREADS_USER_ID", "").strip()
    tok = os.environ.get("THREADS_ACCESS_TOKEN", "").strip()
    if (not uid or not tok) and THREADS_LOCAL_CONFIG.exists():
        cfg = load_json(THREADS_LOCAL_CONFIG, {})
        uid = uid or str(cfg.get("THREADS_USER_ID", "")).strip()
        tok = tok or str(cfg.get("THREADS_ACCESS_TOKEN", "")).strip()
    if uid and tok:
        return uid, tok
    return None


def http_get(url: str, params: dict) -> dict:
    r = SESSION.get(url, params=params, timeout=15)
    body = r.json() if r.content else {}
    if not r.ok or "error" in body:
        raise RuntimeError(f"GET {url} failed ({r.status_code}): {body.get('error', r.text)}")
    return body


def http_post(url: str, data: dict) -> dict:
    r = SESSION.post(url, data=data, timeout=20)
    body = r.json() if r.content else {}
    if not r.ok or "error" in body:
        raise RuntimeError(f"POST {url} failed ({r.status_code}): {body.get('error', r.text)}")
    return body


def classify_comment(text: str) -> str:
    clean = (text or "").strip()
    if not clean:
        return "skip"
    if SPAM_PATTERNS.search(clean):
        return "spam"
    if SKIP_PATTERNS.search(clean):
        return "skip"
    if len(clean) > 180 or SENSITIVE_PATTERNS.search(clean):
        return "needs_human"
    return "ok"


def suggest_reply(comment_id: str, text: str) -> str:
    idx_seed = int(hashlib.sha256(f"{comment_id}:{text}".encode("utf-8")).hexdigest()[:8], 16)
    for pattern, pool in TOPIC_REPLIES:
        if pattern.search(text or ""):
            return pool[idx_seed % len(pool)]
    return DEFAULT_REPLIES[idx_seed % len(DEFAULT_REPLIES)]


def fetch_ig_inbox(uid: str, token: str, engage_state: dict, limit: int = 15) -> tuple[str, list[dict]]:
    prof = http_get(f"{IG_BASE}/{uid}", {"fields": "username", "access_token": token})
    own_user = (prof.get("username") or "").lower()
    media = http_get(
        f"{IG_BASE}/{uid}/media",
        {
            "fields": "id,media_type,permalink,timestamp,caption,comments_count",
            "limit": limit,
            "access_token": token,
        },
    ).get("data", [])

    replied = engage_state.setdefault("replied_ig", {})
    hidden = engage_state.setdefault("hidden_ig", {})
    items: list[dict] = []

    for m in media:
        if not m.get("comments_count"):
            continue
        res = http_get(
            f"{IG_BASE}/{m['id']}/comments",
            {
                "fields": "id,username,text,timestamp,hidden,replies{id,username}",
                "limit": 50,
                "access_token": token,
            },
        )
        for c in res.get("data", []):
            cid = str(c["id"])
            author = (c.get("username") or "").lower()
            if not author or author == own_user:
                continue
            if c.get("hidden") or cid in replied or cid in hidden:
                continue
            child_replies = c.get("replies", {}).get("data", []) if isinstance(c.get("replies"), dict) else []
            if any((r.get("username") or "").lower() == own_user for r in child_replies):
                replied[cid] = {"synced_from_api": True, "at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
                continue
            txt = (c.get("text") or "").strip()
            kind = classify_comment(txt)
            items.append(
                {
                    "platform": "ig",
                    "comment_id": cid,
                    "media_id": m["id"],
                    "permalink": m.get("permalink", ""),
                    "username": c.get("username", ""),
                    "text": txt,
                    "timestamp": c.get("timestamp", ""),
                    "kind": kind,
                    "suggested_reply": suggest_reply(cid, txt) if kind == "ok" else "",
                }
            )
    return own_user, items


def fetch_threads_inbox(uid: str, token: str, engage_state: dict, limit: int = 15) -> tuple[str, list[dict]]:
    prof = http_get(f"{THREADS_BASE}/me", {"fields": "id,username", "access_token": token})
    own_user = (prof.get("username") or "").lower()
    posts = http_get(
        f"{THREADS_BASE}/{uid}/threads",
        {"fields": "id,text,permalink,timestamp", "limit": limit, "access_token": token},
    ).get("data", [])

    replied = engage_state.setdefault("replied_threads", {})
    items: list[dict] = []

    for p in posts:
        try:
            conv = http_get(
                f"{THREADS_BASE}/{p['id']}/conversation",
                {"fields": "id,text,username,timestamp,replied_to,is_reply_owned_by_me", "limit": 50, "access_token": token},
            ).get("data", [])
        except Exception:
            conv = http_get(
                f"{THREADS_BASE}/{p['id']}/replies",
                {"fields": "id,text,username,timestamp", "limit": 50, "access_token": token},
            ).get("data", [])

        # Track which reply IDs already received a reply from our own account
        already_replied_parent_ids = set()
        for r in conv:
            if (r.get("username") or "").lower() == own_user:
                parent_id = (r.get("replied_to") or {}).get("id") if isinstance(r.get("replied_to"), dict) else None
                if parent_id:
                    already_replied_parent_ids.add(str(parent_id))

        for r in conv:
            rid = str(r["id"])
            author = (r.get("username") or "").lower()
            if not author or author == own_user:
                continue
            if rid in replied or rid in already_replied_parent_ids:
                if rid not in replied and rid in already_replied_parent_ids:
                    replied[rid] = {"synced_from_api": True, "at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
                continue
            txt = (r.get("text") or "").strip()
            kind = classify_comment(txt)
            items.append(
                {
                    "platform": "threads",
                    "comment_id": rid,
                    "media_id": p["id"],
                    "permalink": p.get("permalink", ""),
                    "username": r.get("username", ""),
                    "text": txt,
                    "timestamp": r.get("timestamp", ""),
                    "kind": kind,
                    "suggested_reply": suggest_reply(rid, txt) if kind == "ok" else "",
                }
            )
    return own_user, items


def send_ig_reply(comment_id: str, message: str, token: str) -> str:
    res = http_post(f"{IG_BASE}/{comment_id}/replies", {"message": message, "access_token": token})
    return str(res.get("id", ""))


def hide_ig_comment(comment_id: str, token: str) -> bool:
    res = http_post(f"{IG_BASE}/{comment_id}", {"hide": "true", "access_token": token})
    return bool(res.get("success", True))


def send_threads_reply(uid: str, reply_to_id: str, message: str, token: str) -> str:
    created = http_post(
        f"{THREADS_BASE}/{uid}/threads",
        {
            "media_type": "TEXT",
            "text": message[:500],
            "reply_to_id": reply_to_id,
            "access_token": token,
        },
    )
    cid = created["id"]
    deadline = time.time() + 30
    while time.time() < deadline:
        st = http_get(f"{THREADS_BASE}/{cid}", {"fields": "status,error_message", "access_token": token})
        if st.get("status") == "FINISHED":
            break
        if st.get("status") in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Threads reply container gagal: {st}")
        time.sleep(2)
    pub = http_post(f"{THREADS_BASE}/{uid}/threads_publish", {"creation_id": cid, "access_token": token})
    return str(pub.get("id", ""))


def collect_insights(limit: int = 15) -> str:
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [f"# Laporan Engagement & Insights ({now_str})", ""]

    ig_creds = resolve_ig_creds()
    if ig_creds:
        uid, tok = ig_creds
        prof = http_get(f"{IG_BASE}/{uid}", {"fields": "username,followers_count,media_count", "access_token": tok})
        lines.append(f"## Instagram (@{prof.get('username', '-')})")
        lines.append(f"- Followers: **{prof.get('followers_count', 0)}** | Total post: **{prof.get('media_count', 0)}**")
        media = http_get(
            f"{IG_BASE}/{uid}/media",
            {
                "fields": "id,media_type,timestamp,permalink,like_count,comments_count,caption",
                "limit": limit,
                "access_token": tok,
            },
        ).get("data", [])

        insights_available = True
        rows = []
        for m in media:
            extra = {"reach": "-", "saved": "-", "shares": "-"}
            if insights_available:
                try:
                    ins = http_get(
                        f"{IG_BASE}/{m['id']}/insights",
                        {"metric": "reach,saved,shares", "access_token": tok},
                    )
                    for item in ins.get("data", []):
                        extra[item["name"]] = item["values"][0]["value"]
                except Exception:
                    insights_available = False
            title = (m.get("caption") or "").splitlines()[0][:48] if m.get("caption") else "-"
            rows.append((m, extra, title))

        if not insights_available:
            lines.append("- *Catatan: metrik `reach/saved/shares` IG memerlukan tambahan scope `instagram_manage_insights` pada token; saat ini menampilkan `likes` & `comments`.*")
        lines.append("")
        lines.append("| Tanggal | Tipe | Like | Komen | Reach | Save | Share | Ringkasan |")
        lines.append("| :--- | :--- | ---: | ---: | ---: | ---: | ---: | :--- |")
        for m, ex, title in rows:
            dt = (m.get("timestamp") or "")[:10]
            lines.append(
                f"| {dt} | {m.get('media_type', '-')} | {m.get('like_count', 0)} | {m.get('comments_count', 0)} | "
                f"{ex['reach']} | {ex['saved']} | {ex['shares']} | [{title}]({m.get('permalink', '')}) |"
            )
        lines.append("")

    th_creds = resolve_threads_creds()
    if th_creds:
        tuid, ttok = th_creds
        tprof = http_get(f"{THREADS_BASE}/me", {"fields": "username", "access_token": ttok})
        lines.append(f"## Threads (@{tprof.get('username', '-')})")
        tposts = http_get(
            f"{THREADS_BASE}/{tuid}/threads",
            {"fields": "id,media_type,timestamp,permalink,text", "limit": limit, "access_token": ttok},
        ).get("data", [])
        lines.append("")
        lines.append("| Tanggal | Tipe | Views | Like | Reply | Repost | Quote | Ringkasan |")
        lines.append("| :--- | :--- | ---: | ---: | ---: | ---: | ---: | :--- |")
        total_views = 0
        for p in tposts:
            metrics = {"views": 0, "likes": 0, "replies": 0, "reposts": 0, "quotes": 0}
            try:
                ti = http_get(
                    f"{THREADS_BASE}/{p['id']}/insights",
                    {"metric": "views,likes,replies,reposts,quotes", "access_token": ttok},
                )
                for item in ti.get("data", []):
                    metrics[item["name"]] = item["values"][0]["value"]
            except Exception:
                pass
            total_views += int(metrics["views"] or 0)
            dt = (p.get("timestamp") or "")[:10]
            title = (p.get("text") or "").replace("\n", " ")[:48]
            lines.append(
                f"| {dt} | {p.get('media_type', '-')} | {metrics['views']} | {metrics['likes']} | "
                f"{metrics['replies']} | {metrics['reposts']} | {metrics['quotes']} | [{title}]({p.get('permalink', '')}) |"
            )
        lines.append("")
        lines.append(f"- Total views ({len(tposts)} post terakhir): **{total_views}**")
        lines.append("")

    return "\n".join(lines).strip() + "\n"


def self_test() -> None:
    assert classify_comment("cek bio kak promo slot gacor https://spam.id") == "spam"
    assert classify_comment("Mutualan yuuk") == "skip"
    assert classify_comment("aku lagi capek banget sama kerjaan hari ini") == "ok"
    assert classify_comment("x" * 200) == "needs_human"
    assert classify_comment("sedih banget ibu baru meninggal kemarin") == "needs_human"
    r1 = suggest_reply("c123", "tiap malam niat tidur cepat malah begadang")
    assert r1 and "—" not in r1 and len(r1) <= 110
    r2 = suggest_reply("c456", "relate banget kak!")
    assert r2 and "—" not in r2 and len(r2) <= 110
    r3 = suggest_reply("c789", "Terimakasih atas waktu nya Semoga dilimpahkan RizkiNya")
    assert "aamiin" in r3 or "sama-sama" in r3, f"Unexpected reply: {r3}"
    r4 = suggest_reply("c999", "Aslamualikum")
    assert "waalaikumsalam" in r4, f"Unexpected reply: {r4}"
    print("SELF_TEST_OK")


def main() -> None:
    ap = argparse.ArgumentParser(description="Bantu engagement (inbox, auto-reply, moderasi spam) & insights IG + Threads.")
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--inbox", action="store_true", help="Tampilkan komentar & balasan masuk belum dijawab.")
    ap.add_argument("--auto-reply", action="store_true", help="Balas otomatis komentar baru yang aman (rate-limited).")
    ap.add_argument("--hide-spam", action="store_true", help="Sembunyikan komentar spam di IG.")
    ap.add_argument("--dry-run", action="store_true", help="Simulasi tanpa mengirim balasan ke API.")
    ap.add_argument("--max-replies", type=int, default=10, help="Batas maksimal balasan per eksekusi (default 10).")
    ap.add_argument("--limit", type=int, default=15, help="Jumlah post terakhir yang dicek per platform.")
    ap.add_argument("--reply", nargs=3, metavar=("PLATFORM", "COMMENT_ID", "MESSAGE"), help="Balas 1 komentar manual (ig|threads).")
    ap.add_argument("--insights", action="store_true", help="Tampilkan laporan insights IG & Threads.")
    ap.add_argument("--write-report", metavar="PATH", help="Simpan laporan insights ke file Markdown.")
    args = ap.parse_args()

    if args.self_test:
        self_test()
        return

    engage_state = load_json(ENGAGE_STATE_PATH, {"replied_ig": {}, "hidden_ig": {}, "replied_threads": {}})

    if args.reply:
        plat, cid, msg = args.reply
        plat = plat.lower()
        if plat == "ig":
            creds = resolve_ig_creds()
            if not creds:
                raise SystemExit("Kredensial IG tidak ditemukan.")
            rid = send_ig_reply(cid, msg, creds[1])
            engage_state.setdefault("replied_ig", {})[cid] = {
                "reply_id": rid,
                "message": msg,
                "at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
            save_json(ENGAGE_STATE_PATH, engage_state)
            print(f"OK IG reply_id={rid}")
        elif plat == "threads":
            creds = resolve_threads_creds()
            if not creds:
                raise SystemExit("Kredensial Threads tidak ditemukan.")
            rid = send_threads_reply(creds[0], cid, msg, creds[1])
            engage_state.setdefault("replied_threads", {})[cid] = {
                "reply_id": rid,
                "message": msg,
                "at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
            save_json(ENGAGE_STATE_PATH, engage_state)
            print(f"OK Threads reply_id={rid}")
        else:
            raise SystemExit("Platform harus 'ig' atau 'threads'.")
        return

    if args.inbox or args.auto_reply:
        inbox: list[dict] = []
        ig_creds = resolve_ig_creds()
        th_creds = resolve_threads_creds()

        if ig_creds:
            try:
                _, ig_items = fetch_ig_inbox(ig_creds[0], ig_creds[1], engage_state, limit=args.limit)
                inbox.extend(ig_items)
            except Exception as exc:
                print(f"warn IG inbox: {exc}")

        if th_creds:
            try:
                _, th_items = fetch_threads_inbox(th_creds[0], th_creds[1], engage_state, limit=args.limit)
                inbox.extend(th_items)
            except Exception as exc:
                print(f"warn Threads inbox: {exc}")

        print(f"Komentar/balasan baru belum dijawab: {len(inbox)}")
        sent = 0
        hidden_cnt = 0
        needs_human = []

        for item in inbox:
            tag = f"[{item['platform'].upper()}:{item['kind']}] @{item['username']} ({item['comment_id']}): {item['text']}"
            print(f"  {tag}")
            if item["kind"] == "needs_human":
                needs_human.append(item)
                continue
            if item["kind"] == "spam":
                if args.auto_reply and args.hide_spam and item["platform"] == "ig" and ig_creds:
                    if args.dry_run:
                        print("    -> [DRY-RUN] akan hide spam IG")
                    else:
                        hide_ig_comment(item["comment_id"], ig_creds[1])
                        engage_state.setdefault("hidden_ig", {})[item["comment_id"]] = {
                            "text": item["text"],
                            "at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                        }
                        hidden_cnt += 1
                        print("    -> HIDDEN spam IG")
                continue

            if item["kind"] == "ok":
                reply_msg = item["suggested_reply"]
                print(f"    saran: {reply_msg}")
                if args.auto_reply:
                    if sent >= args.max_replies:
                        print("    -> skip (mencapai --max-replies)")
                        continue
                    if args.dry_run:
                        print("    -> [DRY-RUN] akan kirim balasan")
                        sent += 1
                        continue
                    try:
                        if item["platform"] == "ig" and ig_creds:
                            rid = send_ig_reply(item["comment_id"], reply_msg, ig_creds[1])
                            engage_state.setdefault("replied_ig", {})[item["comment_id"]] = {
                                "reply_id": rid,
                                "message": reply_msg,
                                "at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                            }
                            print(f"    -> REPLIED IG ({rid})")
                        elif item["platform"] == "threads" and th_creds:
                            rid = send_threads_reply(th_creds[0], item["comment_id"], reply_msg, th_creds[1])
                            engage_state.setdefault("replied_threads", {})[item["comment_id"]] = {
                                "reply_id": rid,
                                "message": reply_msg,
                                "at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                            }
                            print(f"    -> REPLIED Threads ({rid})")
                        sent += 1
                        time.sleep(2)
                    except Exception as exc:
                        print(f"    -> warn gagal balas: {exc}")

        if needs_human:
            print(f"\nPerlu balasan manual (sensitif/panjang): {len(needs_human)}")
            for nh in needs_human:
                print(f"  - [{nh['platform'].upper()}] @{nh['username']} ({nh['comment_id']}): {nh['text']} | {nh['permalink']}")

        if not args.dry_run:
            save_json(ENGAGE_STATE_PATH, engage_state)
        print(f"Ringkasan: replied={sent}, hidden_spam={hidden_cnt}, needs_human={len(needs_human)}")

    if args.insights or args.write_report:
        report = collect_insights(limit=args.limit)
        print(report)
        if args.write_report:
            out = pathlib.Path(args.write_report)
            if not out.is_absolute():
                out = ROOT / out
            out.write_text(report, encoding="utf-8")
            print(f"Laporan disimpan ke: {out}")

    if not any([args.inbox, args.auto_reply, args.insights, args.write_report]):
        ap.print_help()


if __name__ == "__main__":
    main()
