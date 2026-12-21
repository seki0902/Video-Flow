"""Local media/font helpers used by diagnostics and image reconstruction.

This module intentionally contains no built-in layout templates.  Production
delivery works on draft projects and bound text slots; these helpers are only
for local analysis/diagnostic drawing (ffmpeg discovery, font loading and a
small canvas drawing primitive).
"""
import io
import os
import re
import shutil
from functools import lru_cache
from pathlib import Path

W, H = 1080, 1440


def ff():
    if shutil.which('ffmpeg'):
        return shutil.which('ffmpeg')
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


@lru_cache(maxsize=256)
def font(n, b=False):
    from PIL import ImageFont
    if isinstance(b, str):
        if re.search(r'[\\/:]', b):
            raise ValueError('只允许字体文件名')
        path = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts' / b
        if not path.is_file():
            path = Path('/usr/share/fonts/opentype/noto/NotoSansCJK-'
                        + ('Bold' if b in ('msyhbd.ttc', 'Dengb.ttf', 'simhei.ttf', 'arialbd.ttf', 'segoeuib.ttf') else 'Regular')
                        + '.ttc')
        return ImageFont.truetype(str(path), n)
    path = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts' / ('msyhbd.ttc' if b else 'msyh.ttc')
    if path.exists():
        return ImageFont.truetype(str(path), n)
    name = 'Bold' if b else 'Regular'
    return ImageFont.truetype('/usr/share/fonts/opentype/noto/NotoSansCJK-' + name + '.ttc', n, index=2)


def draw_text_on(image, xy, text, size, color, bold=False):
    """Draw one diagnostic text item without baking it into a reusable plate."""
    from PIL import ImageDraw
    ImageDraw.Draw(image).text(xy, text, font=font(size, bold), fill=color, anchor='lt')
    return image


class Page:
    """A minimal drawable page used by local diagnostics only.

    No page type selects a fixed layout and no template fallback exists here.
    """

    def __init__(self, kind, base):
        self.kind = kind
        self.base = base
        self.ops = []
        self.layers = []
        self.duration = 0.0

    def box(self, x, y, w, h, c, r=0, t=0):
        self.ops.append((t, 'b', x, y, w, h, c, r))

    def label(self, x, y, s, n, c, b=True, t=0, hot='', ink=None):
        if not s:
            return
        if hot and hot in s:
            f = font(n, b)
            left, _, _right = s.partition(hot)
            at = x + round(f.getlength(left))
            size = round(f.getlength(hot))
            self.box(at - 2, y + int(n * .68), size + 4, int(n * .43), ink or '#ffda76', 4, t)
        self.ops.append((t, 't', x, y, s, n, c, b))

    def draw(self, upto):
        from PIL import ImageDraw
        canvas = self.base.copy()
        d = ImageDraw.Draw(canvas)
        for time, typ, x, y, a, b, c, v in self.ops:
            if time > upto:
                continue
            if typ == 'b':
                d.rounded_rectangle((x, y, x + a, y + b), v, fill=c)
            else:
                d.text((x, y), a, font=font(b, v), fill=c, anchor='lt')
        return canvas


def write_video(pipe, page, browser=None, path=None, transition=4):
    """Encode a diagnostic page sequence to an ffmpeg stdin pipe."""
    from PIL import Image
    prev = None
    index = 0
    n = round(page.duration * 30)
    for t in sorted({0} | {op[0] for op in page.ops}):
        img = page.draw(t)
        if prev is not None:
            raw = prev.tobytes()
            target = min(round(t * 30), n - 1)
            while index < target:
                pipe.write(raw)
                index += 1
            fade = min(transition, max(0, target + transition - index), n - index)
            for j in range(1, fade + 1):
                pipe.write(Image.blend(prev, img, 1 - (1 - j / fade) ** 3).tobytes())
                index += 1
        prev = img
    raw = prev.tobytes()
    while index < n:
        pipe.write(raw)
        index += 1
    return prev, index
