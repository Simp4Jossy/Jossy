"""Welcome banner for new members: their profile picture, their name and a warm welcome.

make_banner() returns PNG bytes. Needs Pillow (pip install Pillow). If anything here
fails, the caller falls back to a plain text welcome, so a banner problem never means
a missing welcome.
"""
import io
import os
import unicodedata

try:
    from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps
except Exception:                      # Pillow not installed
    Image = None

W, H = 1200, 630

FONT_PATHS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
    "/mnt/c/Windows/Fonts/arialbd.ttf",
    "/mnt/c/Windows/Fonts/segoeuib.ttf",
]


def available():
    return Image is not None


def _font(size):
    for path in FONT_PATHS:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                continue
    try:
        return ImageFont.load_default(size=size)     # Pillow 10.1+, scalable
    except Exception:
        return ImageFont.load_default()


def clean_name(name, fallback="New member", limit=26):
    """Makes a Telegram name safe to draw: fancy letters become plain letters, emoji and
    scripts the font cannot draw are dropped. The real name stays in the caption."""
    name = unicodedata.normalize("NFKC", name or "")
    out = []
    for ch in name:
        cat = unicodedata.category(ch)
        if cat.startswith(("L", "N", "P", "Z")) or ch in "-_.":
            o = ord(ch)
            if 0x2E80 <= o <= 0xD7AF or 0xF900 <= o <= 0xFAFF:   # CJK / Hangul: no glyphs
                return fallback
            if cat.startswith("Z"):
                ch = " "
            out.append(ch)
    text = " ".join("".join(out).split())
    if len(text) > limit:                      # cut at a word, never in the middle of one
        cut = text[:limit].rsplit(" ", 1)[0] if " " in text[:limit] else text[:limit - 1]
        text = cut.rstrip(" -_.") + "…"
    return text or fallback


def _fit(draw, text, max_width, start, minimum=30):
    size = start
    while size > minimum:
        font = _font(size)
        if draw.textlength(text, font=font) <= max_width:
            return font
        size -= 4
    return _font(minimum)


def _background(photo):
    """A soft blurred, darkened copy of the profile picture, or a gradient without one."""
    if photo is not None:
        bg = ImageOps.fit(photo.convert("RGB"), (W, H), Image.LANCZOS)
        bg = bg.filter(ImageFilter.GaussianBlur(36))
        bg = Image.blend(bg, Image.new("RGB", (W, H), (12, 8, 30)), 0.62)
    else:
        corners = Image.new("RGB", (2, 2))
        corners.putdata([(88, 40, 160), (30, 60, 150), (150, 40, 120), (20, 110, 140)])
        bg = corners.resize((W, H), Image.BICUBIC)
        bg = Image.blend(bg, Image.new("RGB", (W, H), (10, 8, 28)), 0.25)
    # vignette so the text always reads well
    shade = Image.new("L", (W, H), 0)
    ImageDraw.Draw(shade).ellipse((-W * 0.25, -H * 0.4, W * 1.25, H * 1.4), fill=255)
    shade = shade.filter(ImageFilter.GaussianBlur(120))
    dark = Image.new("RGB", (W, H), (0, 0, 0))
    return Image.composite(bg, dark, shade.point(lambda v: 90 + v * 165 // 255))


def _avatar(photo, name, size):
    """Round profile picture; initials on a colour if there is no photo."""
    if photo is not None:
        face = ImageOps.fit(photo.convert("RGB"), (size, size), Image.LANCZOS)
    else:
        face = Image.new("RGB", (size, size), (110, 70, 190))
        d = ImageDraw.Draw(face)
        initials = "".join(w[0] for w in name.split()[:2]).upper() or "?"
        font = _font(int(size * 0.42))
        w = d.textlength(initials, font=font)
        d.text(((size - w) / 2, size * 0.27), initials, font=font, fill=(255, 255, 255))
    mask = Image.new("L", (size * 4, size * 4), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size * 4 - 1, size * 4 - 1), fill=255)
    mask = mask.resize((size, size), Image.LANCZOS)
    face.putalpha(mask)
    return face


def make_banner(photo_bytes, name, group, member_no=None):
    """PNG bytes of the welcome banner."""
    if Image is None:
        raise RuntimeError("Pillow is not installed")
    photo = None
    if photo_bytes:
        try:
            photo = Image.open(io.BytesIO(photo_bytes))
            photo.load()
        except Exception:
            photo = None
    shown = clean_name(name)
    group = clean_name(group, "the group", limit=34)

    img = _background(photo).convert("RGBA")

    # soft glow + white ring + picture
    size, cx, cy = 250, W // 2, 205
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse((cx - size // 2 - 26, cy - size // 2 - 26,
                                  cx + size // 2 + 26, cy + size // 2 + 26),
                                 fill=(255, 255, 255, 90))
    img = Image.alpha_composite(img, glow.filter(ImageFilter.GaussianBlur(24)))
    ring = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(ring).ellipse((cx - size // 2 - 9, cy - size // 2 - 9,
                                  cx + size // 2 + 9, cy + size // 2 + 9),
                                 fill=(255, 255, 255, 255))
    img = Image.alpha_composite(img, ring)
    face = _avatar(photo, shown, size)
    img.alpha_composite(face, (cx - size // 2, cy - size // 2))

    d = ImageDraw.Draw(img)

    def centred(text, y, font, fill, spacing=0):
        if spacing:
            total = sum(d.textlength(c, font=font) for c in text) + spacing * (len(text) - 1)
            x = (W - total) / 2
            for c in text:
                d.text((x, y), c, font=font, fill=fill)
                x += d.textlength(c, font=font) + spacing
        else:
            d.text(((W - d.textlength(text, font=font)) / 2, y), text, font=font, fill=fill)

    centred("WELCOME", 352, _font(40), (255, 214, 120), spacing=16)
    centred(shown, 405, _fit(d, shown, W - 160, 84), (255, 255, 255))
    centred(f"to {group}", 505, _fit(d, f"to {group}", W - 220, 40, 24), (220, 214, 245))
    foot = "We're glad to have you here"
    if member_no:
        foot += f"  •  Member #{member_no}"
    centred(foot, 566, _font(28), (180, 172, 215))

    out = io.BytesIO()
    img.convert("RGB").save(out, "PNG", optimize=True)
    return out.getvalue()
