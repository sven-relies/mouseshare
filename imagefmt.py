"""Windows clipboard bitmap (CF_DIB) <-> PNG conversion, using Pillow."""

import traceback


def dib_to_png(dib):
    """CF_DIB (a BMP file without its 14-byte header) -> PNG, via Pillow."""
    import io
    import struct
    try:
        from PIL import Image
        header_size, = struct.unpack_from("<I", dib, 0)
        bit_count, compression = struct.unpack_from("<HI", dib, 14)
        colors_used, = struct.unpack_from("<I", dib, 32) if header_size >= 36 else (0,)
        masks = 12 if (header_size == 40 and compression == 3) else 0  # BI_BITFIELDS
        palette = (colors_used or (1 << bit_count if bit_count <= 8 else 0)) * 4
        offset = 14 + header_size + masks + palette
        bmp = b"BM" + struct.pack("<IHHI", 14 + len(dib), 0, 0, offset) + dib
        out = io.BytesIO()
        Image.open(io.BytesIO(bmp)).save(out, "PNG")
        return out.getvalue()
    except Exception:
        traceback.print_exc()
        return None


def png_to_dib(png):
    import io
    try:
        from PIL import Image
        img = Image.open(io.BytesIO(png))
        if img.mode in ("RGBA", "LA", "P"):
            bg = Image.new("RGB", img.size, (255, 255, 255))  # most Windows apps ignore DIB alpha
            bg.paste(img.convert("RGBA"), mask=img.convert("RGBA").getchannel("A"))
            img = bg
        out = io.BytesIO()
        img.convert("RGB").save(out, "BMP")
        return out.getvalue()[14:]
    except Exception:
        traceback.print_exc()
        return None
