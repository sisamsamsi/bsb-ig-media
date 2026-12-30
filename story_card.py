import pathlib
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = pathlib.Path(__file__).resolve().parent
FONT_DIR = ROOT / "assets" / "fonts"
FONT_BOLD = FONT_DIR / "PlusJakartaSans_800ExtraBold.ttf"
FONT_MED = FONT_DIR / "PlusJakartaSans_500Medium.ttf"

CANVAS_W = 1080
CANVAS_H = 1920


def _load_font(path: pathlib.Path, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    if path.exists():
        return ImageFont.truetype(str(path), size=size)
    return ImageFont.load_default()


def _sample_edge_color(img: Image.Image) -> tuple[int, int, int]:
    rgb = img.convert("RGB")
    w, h = rgb.size
    pts = [
        (10, 10),
        (w - 11, 10),
        (10, h - 11),
        (w - 11, h - 11),
        (w // 2, 10),
        (w // 2, h - 11),
    ]
    samples = [rgb.getpixel((max(0, min(w - 1, x)), max(0, min(h - 1, y)))) for x, y in pts]
    r = sum(c[0] for c in samples) // len(samples)
    g = sum(c[1] for c in samples) // len(samples)
    b = sum(c[2] for c in samples) // len(samples)
    return (r, g, b)


def _scale_rgb(color: tuple[int, int, int], factor: float) -> tuple[int, int, int]:
    return tuple(max(0, min(255, int(round(c * factor)))) for c in color)


def _pick_theme(edge: tuple[int, int, int]) -> dict:
    lum = 0.299 * edge[0] + 0.587 * edge[1] + 0.114 * edge[2]
    if lum < 75:
        return {
            "bg_top": (22, 21, 19),
            "bg_bot": (13, 12, 11),
            "pill_bg": (42, 39, 35),
            "pill_text": (246, 243, 238),
            "title_text": (246, 243, 238),
            "sub_text": (190, 182, 172),
            "border": (255, 255, 255, 34),
            "shadow": (0, 0, 0, 120),
        }
    if lum < 175:
        return {
            "bg_top": _scale_rgb(edge, 0.78),
            "bg_bot": _scale_rgb(edge, 0.58),
            "pill_bg": _scale_rgb(edge, 0.45),
            "pill_text": (246, 243, 238),
            "title_text": (246, 243, 238),
            "sub_text": (236, 222, 214),
            "border": (255, 255, 255, 48),
            "shadow": (20, 10, 8, 95),
        }
    return {
        "bg_top": (238, 232, 223),
        "bg_bot": (226, 218, 207),
        "pill_bg": (168, 68, 45),
        "pill_text": (255, 253, 251),
        "title_text": (43, 37, 32),
        "sub_text": (110, 97, 87),
        "border": (43, 37, 32, 26),
        "shadow": (43, 37, 32, 48),
    }


def _make_gradient(top: tuple[int, int, int], bot: tuple[int, int, int]) -> Image.Image:
    grad = Image.new("RGB", (1, CANVAS_H))
    px = grad.load()
    for y in range(CANVAS_H):
        t = y / (CANVAS_H - 1)
        px[0, y] = (
            int(top[0] + (bot[0] - top[0]) * t),
            int(top[1] + (bot[1] - top[1]) * t),
            int(top[2] + (bot[2] - top[2]) * t),
        )
    return grad.resize((CANVAS_W, CANVAS_H), Image.Resampling.BILINEAR)


def _wrap_text(draw: ImageDraw.ImageDraw, text: str, font, max_w: int, max_lines: int = 2) -> list[str]:
    words = (text or "").strip().split()
    if not words:
        return []
    lines: list[str] = []
    cur = words[0]
    for w in words[1:]:
        cand = f"{cur} {w}"
        if draw.textlength(cand, font=font) <= max_w:
            cur = cand
        else:
            lines.append(cur)
            cur = w
            if len(lines) == max_lines - 1:
                break
    remaining = words[len(" ".join(lines + [cur]).split()):]
    if remaining:
        cur = cur + " " + " ".join(remaining)
    while len(cur) > 3 and draw.textlength(cur, font=font) > max_w:
        cur = cur[:-2].rstrip() + "…"
    lines.append(cur)
    return lines[:max_lines]


def render_story_card(
    src_image: pathlib.Path,
    out_path: pathlib.Path,
    badge_text: str = "POST BARU  ·  @belum.sempat.bilang",
    prompt_text: str = "",
    cta_text: str = "Cek feed di profil  ·  balas story ini kalau relate",
) -> pathlib.Path:
    with Image.open(src_image) as opened:
        src = opened.convert("RGB")
    theme = _pick_theme(_sample_edge_color(src))
    canvas = _make_gradient(theme["bg_top"], theme["bg_bot"]).convert("RGBA")

    # Fit source image neatly into 900x1125 card (exact 4:5), centered vertically above footer.
    max_w, max_h = 900, 1125
    scale = min(max_w / src.width, max_h / src.height)
    card_w = int(round(src.width * scale))
    card_h = int(round(src.height * scale))
    card = src.resize((card_w, card_h), Image.Resampling.LANCZOS)

    card_x = (CANVAS_W - card_w) // 2
    card_y = 315 + (max_h - card_h) // 2
    radius = 30

    # Soft drop shadow
    shadow_layer = Image.new("RGBA", (CANVAS_W, CANVAS_H), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow_layer)
    sd.rounded_rectangle(
        (card_x, card_y + 18, card_x + card_w, card_y + card_h + 18),
        radius=radius,
        fill=theme["shadow"],
    )
    shadow_layer = shadow_layer.filter(ImageFilter.GaussianBlur(radius=26))
    canvas = Image.alpha_composite(canvas, shadow_layer)

    # Rounded card mask + paste
    mask = Image.new("L", (card_w, card_h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, card_w, card_h), radius=radius, fill=255)
    card_rgba = card.convert("RGBA")
    card_rgba.putalpha(mask)
    canvas.alpha_composite(card_rgba, (card_x, card_y))

    # Subtle card border
    overlay = Image.new("RGBA", (CANVAS_W, CANVAS_H), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    od.rounded_rectangle(
        (card_x, card_y, card_x + card_w - 1, card_y + card_h - 1),
        radius=radius,
        outline=theme["border"],
        width=2,
    )

    # Top badge pill (inside IG Story safe zone: y >= 210)
    f_badge = _load_font(FONT_BOLD, 24)
    bw = od.textlength(badge_text, font=f_badge)
    pill_pad_x, pill_h = 30, 52
    pill_w = int(bw + pill_pad_x * 2)
    pill_x = (CANVAS_W - pill_w) // 2
    pill_y = 220
    od.rounded_rectangle(
        (pill_x, pill_y, pill_x + pill_w, pill_y + pill_h),
        radius=pill_h // 2,
        fill=theme["pill_bg"],
    )
    od.text(
        (CANVAS_W / 2, pill_y + pill_h / 2),
        badge_text,
        font=f_badge,
        fill=theme["pill_text"],
        anchor="mm",
    )

    # Bottom prompt + CTA (safe above IG Story reply bar: y <= 1680)
    f_prompt = _load_font(FONT_BOLD, 34)
    f_cta = _load_font(FONT_MED, 25)
    text_y = card_y + card_h + 56
    prompt_lines = _wrap_text(od, prompt_text, f_prompt, max_w=880, max_lines=2)
    for ln in prompt_lines:
        od.text((CANVAS_W / 2, text_y), ln, font=f_prompt, fill=theme["title_text"], anchor="ma")
        text_y += 46

    text_y += 16 if prompt_lines else 26
    od.text((CANVAS_W / 2, text_y), cta_text, font=f_cta, fill=theme["sub_text"], anchor="ma")

    canvas = Image.alpha_composite(canvas, overlay).convert("RGB")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path, format="JPEG", quality=92, optimize=True)
    return out_path
