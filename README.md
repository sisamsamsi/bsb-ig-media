# bsb-ig-media

Media staging, penjadwalan otomatis Instagram `@belum.sempat.bilang` (Feed, Carousel, Reels + Auto-Story 9:16), Threads `@belumsempatbilang_`, dan bantuan engagement/insights lewat Meta Graph API (`v27.0`), Threads API (`v1.0`), dan GitHub Actions.

## Fitur Aktif
1. **Auto-Publish IG + Auto-Story** ([publish_ig.py](publish_ig.py), [story_card.py](story_card.py), [.github/workflows/publish_ig.yml](.github/workflows/publish_ig.yml))
   - Otomatis menerbitkan `IMAGE`, `CAROUSEL`, dan `REELS` sesuai `schedule.json` + komentar pemantik (`starter_comment`).
   - Langsung menerbitkan **Instagram Story 9:16** setelah setiap post/Reels tayang (default `auto_story: true`, bisa dimatikan per item dengan `"auto_story": false`).
   - Untuk `IMAGE` & `CAROUSEL`, kartu Story 9:16 dirender otomatis ke `media/stories/<id>.jpg` mengikuti palet tema (terang/gelap/terracotta) lalu dihapus otomatis setelah terbit.
2. **Auto-Publish Threads** ([publish_threads.py](publish_threads.py), [.github/workflows/publish_threads.yml](.github/workflows/publish_threads.yml))
   - Menjadwalkan post foto/quote/video Threads + `self_reply` + hapus media setelah tayang.
3. **Engagement & Insights IG + Threads** ([engage.py](engage.py), [.github/workflows/engage.yml](.github/workflows/engage.yml))
   - Cek komentar/balasan masuk yang belum dijawab (`--inbox`).
   - Auto-reply komentar aman bergaya *belum sempat bilang* + sembunyikan spam IG (`--auto-reply --hide-spam`), melewati komentar panjang/sensitif agar dibalas manual.
   - Laporan performa IG & Threads (`--insights --write-report ENGAGEMENT_REPORT.md`).

## Secrets wajib di repository
Atur di **Settings -> Secrets and variables -> Actions**:
- `IG_USER_ID`
- `IG_ACCESS_TOKEN`
- `THREADS_USER_ID`
- `THREADS_ACCESS_TOKEN`

Jangan pernah commit `ig_config.json`, `threads_config.json`, atau token apa pun ke repo ini.
