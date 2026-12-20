"""Conservative visual cues for human review of sampled exported frames."""
import numpy as np


def text_cues(im, boxes):
    """Return low-contrast and very-small-text candidates from OCR regions.

    OCR boxes include background. Percentiles approximate local contrast and
    cannot establish actual foreground colors or intentional styling.
    """
    gray = np.asarray(im.convert('L'))
    height, width = gray.shape
    low, small = [], []
    for x, y, w, h, text in boxes:
        if not isinstance(text, str) or len(text.strip()) < 4 or w <= 0 or h <= 0:
            continue
        x0, y0 = max(0, int(x)), max(0, int(y))
        x1, y1 = min(width, int(x+w)), min(height, int(y+h))
        if x1 <= x0 or y1 <= y0:
            continue
        # Long horizontal regions provide more reliable size estimates.
        if w >= h * 2 and h / height < .018 and len(text.strip()) >= 6:
            small.append(text[:24])
        crop = gray[y0:y1, x0:x1]
        if crop.size < 100 or h < 8:
            continue
        p10, p90 = np.percentile(crop, [10, 90])
        # Very low tonal range is only a cue. Exclude flat OCR hallucinations.
        if 4 <= p90 - p10 < 32:
            low.append(text[:24])
    return low, small


def transient_cues(samples):
    """Find isolated changes in 4 fps grayscale previews.

    A candidate must return to approximately the previous scene in the next
    sample. Ordinary cuts and sustained changes are excluded. This cannot
    detect events between samples or determine whether an overlay is intended.
    """
    a = np.asarray(samples)
    if a.ndim != 3 or len(a) < 3:
        return []
    a = a.astype(np.int16)
    found = []
    for i in range(1, len(a)-1):
        d1 = np.abs(a[i] - a[i-1])
        d2 = np.abs(a[i] - a[i+1])
        dr = np.abs(a[i-1] - a[i+1])
        before, after, return_dist = d1.mean(), d2.mean(), dr.mean()
        whole = min(before, after) >= 18 and return_dist <= 6 and return_dist < min(before, after)*.25
        # Also inspect sizeable local regions for a brief overlay. Require
        # adjacent tiles to change together to suppress cursor-sized motion.
        tiles = []
        for rows in np.array_split(np.arange(a.shape[1]), 4):
            row = []
            for cols in np.array_split(np.arange(a.shape[2]), 4):
                if not len(rows) or not len(cols):
                    row.append(False)
                    continue
                ix = np.ix_(rows, cols)
                change = min(d1[ix].mean(), d2[ix].mean())
                row.append(change >= 35 and dr[ix].mean() <= 8 and dr[ix].mean() < change*.25)
            tiles.append(row)
        tiles = np.asarray(tiles)
        local = np.any(tiles[:-1, :] & tiles[1:, :]) or np.any(tiles[:, :-1] & tiles[:, 1:])
        if whole or local:
            found.append(i / 4)
    return found
