"""The voter's "I Voted" badge (added 2026-10-31).

A small downloadable PNG the voter earns by actually voting:
their name, the election, the ballot type and the date, in the
website's colours. Pure function - no database access here; the
route gathers the facts and passes them in.

Pillow is required. Where Pillow is not installed this returns
None and the website simply does not offer the badge - the same
graceful-degradation rule as the face engine.
"""
import io


def _font(size, bold=True):
    from PIL import ImageFont
    names = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
        if bold else
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "C:\\Windows\\Fonts\\arialbd.ttf" if bold
        else "C:\\Windows\\Fonts\\arial.ttf",
        "arialbd.ttf" if bold else "arial.ttf",
    ]
    for name in names:
        try:
            return ImageFont.truetype(name, size)
        except Exception:
            continue
    try:
        return ImageFont.load_default(size=size)
    except Exception:
        return ImageFont.load_default()


def make_badge(voter_name, election_title, ballot_type, date_str):
    """PNG bytes for the badge, or None when Pillow is unavailable."""
    try:
        from PIL import Image, ImageDraw
    except Exception:
        return None

    W, H = 1000, 640
    TEAL = (15, 118, 110)
    DARK = (17, 24, 39)
    GREY = (100, 116, 139)
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)

    # Frame + header band
    d.rounded_rectangle([14, 14, W - 14, H - 14], radius=28,
                        outline=TEAL, width=8)
    d.rounded_rectangle([14, 14, W - 14, 150], radius=28, fill=TEAL)
    d.rectangle([14, 90, W - 14, 150], fill=TEAL)
    d.text((W // 2, 82), "BLOCKCHAIN-BASED VOTING SYSTEM",
           font=_font(34), fill="white", anchor="mm")

    # The tick, drawn as lines so every font can render it
    cx, cy, r = W // 2, 245, 52
    d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=TEAL, width=7)
    d.line([cx - 26, cy + 2, cx - 8, cy + 22], fill=TEAL, width=10,
           joint="curve")
    d.line([cx - 8, cy + 22, cx + 30, cy - 24], fill=TEAL, width=10,
           joint="curve")

    d.text((W // 2, 345), "I VOTED", font=_font(74), fill=TEAL,
           anchor="mm")
    # Audit-5 hygiene: cap the name so a long voter name cannot
    # overflow the badge (the title below is already capped).
    badge_name = str(voter_name or "Voter")
    if len(badge_name) > 30:
        badge_name = badge_name[:27] + "..."
    d.text((W // 2, 415), badge_name, font=_font(44),
           fill=DARK, anchor="mm")

    title = str(election_title or "")
    if len(title) > 44:
        title = title[:41] + "..."
    d.text((W // 2, 472), title, font=_font(32, bold=False),
           fill=DARK, anchor="mm")
    ballot = {"NA": "National Assembly (NA) Ballot",
              "PA": "Provincial Assembly (PA) Ballot"}.get(
                  ballot_type, f"{ballot_type} Ballot")
    d.text((W // 2, 518), ballot, font=_font(30, bold=False),
           fill=GREY, anchor="mm")
    if date_str:
        d.text((W // 2, 560), f"Vote cast on {date_str}",
               font=_font(26, bold=False), fill=GREY, anchor="mm")
    d.text((W // 2, H - 42),
           "Verified on Ethereum Sepolia - commit-reveal voting",
           font=_font(22, bold=False), fill=GREY, anchor="mm")

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
