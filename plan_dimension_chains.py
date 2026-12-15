"""Read the adjacent segment chain independently of the printed overall length.

Coordinates are in the EXIF-oriented source image. Only after OCR do we compare
the labels with pixel spans and add a complete chain. Never fill missing digits
by subtracting other labels from the overall dimension.
"""
from functools import lru_cache

import numpy as np
from PIL import Image, ImageOps

from plan_dimensions import _digits, _kernel, _normalize, _rails, _NAMES


@lru_cache(maxsize=4)
def _templates(font):
    """Project ordinary installed glyphs into a 7-high, 4-wide sampling window."""
    source = _digits(font)
    gh, gw = source.shape[-2:]
    pitches = np.arange(.605, .83, .015) * 7
    offsets = np.arange(10) / 10
    dy = np.arange(-2, 3) * .05
    edges = np.arange(5)[None, None, :] - 2 - offsets[None, :, None]
    horizontal = _kernel((edges / pitches[:, None, None] + .5) * gw, gw)
    vertical = _kernel((np.arange(8) / 7 + dy[:, None]) * gh, gh)
    sampled = (vertical[:, None] @ source).reshape(-1, gw).T
    matrix = (horizontal @ sampled).reshape(len(pitches), 10, 4, len(dy), 10, 7)
    matrix = matrix.transpose(0, 1, 3, 4, 5, 2)
    return pitches, _normalize(matrix.reshape(*matrix.shape[:4], -1))


def _match(patch, center, count, font, occluded):
    pitches, bank = _templates(font)
    windows = np.lib.stride_tricks.sliding_window_view(patch, (7, 4))[0].reshape(-1, 28)
    target = _normalize(np.maximum(windows.astype('f') - 12, 0))
    centers = np.arange(-19, 20) * .1 + center
    nominal = centers[:, None, None] + pitches[None, :, None] * (np.arange(count) - (count-1)/2)
    pixel = np.floor(nominal + .05).astype(int)
    phase = np.clip(np.rint((nominal - pixel) * 10).astype(int), 0, 9)
    x = target[pixel-2]
    samples = bank[np.arange(len(pitches))[None, :, None], phase]
    if occluded.any():
        # Projection lines can cross a callout. Ignore those columns both in
        # the observed pixels and in the reference glyph.
        mask = np.lib.stride_tricks.sliding_window_view(~occluded, 4)[pixel-2]
        mask = np.tile(mask, 7)
        samples = _normalize(samples * mask[:, :, :, None, None, :])
        x = _normalize(x * mask)
    scores = np.einsum('abcdeF,abcF->abcde', samples, x).transpose(0, 1, 3, 2, 4)
    # Allow subpixel kerning within a shared pitch, with a shift penalty.
    best = scores[7:-7].copy()
    for k in range(1, 8):
        np.maximum(best, scores[7+k:len(scores)-7+k] - .002*k, out=best)
        np.maximum(best, scores[7-k:len(scores)-7-k] - .002*k, out=best)
    fit = best.max(axis=-1).mean(axis=-1)
    idx = np.unravel_index(fit.argmax(), fit.shape)
    digits = best[idx]
    margin = np.diff(np.sort(digits)[:, -2:], axis=1).min()
    token = ''.join(map(str, digits.argmax(axis=-1)))
    return (float(fit[idx]), token, float(digits.max(axis=-1).min()), float(margin),
            float(centers[7+idx[0]]), float(pitches[idx[1]]))


def _label(ink, y, start, end, heads, height, font):
    """Look above the rail or to the side of a narrow span on a leader."""
    leader = end-start < 2.35*height
    center = (start + end) / 2
    if leader:
        center += (1.44 if heads else 1.7) * height
        rows = [-2] if heads else [5/7, 6/7]
    else:
        rows = [-8/7, -1]
    x = round(center) - 2*height
    scale = height / 7
    matches = []
    for offset in rows:
        row = y + round(offset*height)
        if row < 0 or row+height > len(ink) or x < 0 or x+4*height > ink.shape[1]:
            continue
        patch = ink[row:row+height, x:x+4*height].copy()
        if not leader:
            patch[:, :max(0, start+round(2*scale)-x)] = 0
            patch[:, max(0, end-round(scale)-x):] = 0
        if height != 7:
            patch = np.asarray(Image.fromarray(patch).resize((28, 7), Image.Resampling.LANCZOS))
        occluded = patch.min(axis=0) > 155 if leader else np.zeros(28, bool)
        if occluded.sum() > 2 or patch.max() < 60:
            continue
        for count in ([3] if leader else [3, 4]):
            matches.append((*_match(patch, (center-x)/scale, count, font, occluded), row))
    if not matches:
        return dict(status='uncertain', value_mm=None, reason='未找到可读数字')
    score, text, weakest, margin, fitted, pitch, row = max(matches)
    width = pitch * len(text) / 2
    area = [round(x+(fitted-width)*scale), row, round(x+(fitted+width)*scale), row+height]
    # Resampling can erase the stroke distinguishing a pair of similar digits.
    # Demand stronger evidence whenever another raster conversion is involved.
    required_margin = .02 if height == 7 else .04
    ok = score >= .9 and weakest >= .8 and margin >= required_margin and not text.startswith('0')
    return dict(status='image_estimate' if ok else 'uncertain',
                value_mm=int(text) if ok else None, text=text, label_box_px=area,
                placement='leader' if leader else 'inline', glyph_match=round(score, 4),
                weakest_match=round(weakest, 4), min_margin=round(margin, 4),
                reason='' if ok else '字形或字符区分度不足')


def _ticks(ink, y, start, end, height):
    # A slash or perpendicular tick must straddle the rail.
    step = max(1, round(height*.15))
    if y < step or y+step >= len(ink):
        return []
    below, above = ink[y+step], ink[y-step]
    score = np.minimum(np.maximum(below, np.roll(below, step)),
                       np.maximum(above, np.roll(above, -step)))
    cols = np.flatnonzero(score > 165)
    runs = np.split(cols, np.where(np.diff(cols) > 1)[0]+1)
    ticks = [round(np.average(g, weights=score[g])) for g in runs
             if len(g) and start+.5*height < g.mean() < end-.5*height]
    return [start, *ticks, end] if 1 <= len(ticks) <= 80 else []


def _segments(ink, read):
    side = read['side']
    vertical = side in ('left', 'right')
    heads = side in ('top', 'left')
    a, b = read['start_px'], read['end_px']
    box = read['label_box_px']
    if vertical:
        ink = np.rot90(ink, -1)
        w = ink.shape[1]
        start, end, outer, height = w-b[1], w-a[1], a[0], box[2]-box[0]
    else:
        start, end, outer, height = a[0], b[0], a[1], box[3]-box[1]
    start, end, height = map(round, (start, end, height))
    if not (0 <= start < end <= ink.shape[1] and 6 <= height <= 120):
        return []
    font = read.get('font', 'simfang.ttf')
    if font not in ('simfang.ttf', 'simsun.ttc', 'arial.ttf', 'DejaVuSans.ttf') or _digits(font) is None:
        return []
    # Crop around the total dimension so margins cannot hide a short rail.
    x0 = max(0, start-height)
    y0 = max(0, round(outer)-12*height)
    crop = ink[y0:round(outer)+12*height, x0:end+height]
    candidates = [r+y0 for r, left, right in _rails(crop)
                  if height < (r+y0-outer)*(1 if heads else -1) < 12*height
                  and abs(left+x0-start)+abs(right+x0-end) <= max(6, .03*(end-start))]
    if not candidates:
        return []
    y = round(min(candidates, key=lambda r: abs(r-outer)))
    ticks = _ticks(ink, y, start, end, height)
    segments = []
    for p, q in zip(ticks, ticks[1:]):
        item = _label(ink, y, p, q, heads, height, font)
        item.update(start_px=[p, y], end_px=[q, y])
        if vertical:
            item.update(start_px=[y, w-q], end_px=[y, w-p])
            if 'label_box_px' in item:
                x1, y1, x2, y2 = item['label_box_px']
                item['label_box_px'] = [y1, w-x2, y2, w-x1]
        segments.append(item)
    # Compare the independently read spans with one another, never using the
    # printed total to choose or repair a digit. Allow for tick quantization.
    pairs = [(s, q-p) for s, p, q in zip(segments, ticks, ticks[1:]) if s['value_mm']]
    ratios = [s['value_mm']/span for s, span in pairs if span >= 3*height]
    if len(ratios) >= 3:
        typical = float(np.median(ratios))
        for item, span in pairs:
            if abs(item['value_mm']/typical - span) > max(.32*height, .05*span):
                item.update(status='uncertain', value_mm=None, reason='分段字形与刻度跨度不相符')
    if vertical:
        segments.reverse()
    return segments


def _chain(side, total, segments):
    values = [s['value_mm'] for s in segments]
    count = sum(v is not None for v in values)
    complete = total is not None and count == len(values) and count >= 2
    result = sum(values) if complete else None
    delta = result-total if complete else None
    status = 'incomplete' if not complete else ('mismatch' if delta else 'closed')
    return dict(side=side, total_mm=total, segments=segments, recognized_count=count,
                sum_mm=result, difference_mm=delta, status=status)


def read_chains(path, reads):
    """Compare each printed chain to its own total. Signed error = sum - total."""
    with Image.open(path) as raw:
        if raw.width*raw.height > 50_000_000:
            raise ValueError('底图超过 5000 万像素，请先按比例缩小')
        upright = ImageOps.exif_transpose(raw)
        if 'A' in upright.getbands() or 'transparency' in raw.info:
            rgba = upright.convert('RGBA')
            upright = Image.new('L', rgba.size, 255)
            upright.paste(rgba.convert('L'), mask=rgba.getchannel('A'))
        image = upright.convert('L')
    ink = 255 - np.asarray(image)
    if sum(image.histogram()[:90]) > ink.size/2:
        ink = 255 - ink
    chains, issues = [], []
    by_side = {r['side']: r for r in reads}
    for side, name in _NAMES.items():
        row = by_side.get(side, {})
        parts = _segments(ink, row) if all(k in row for k in ('start_px','end_px','label_box_px')) else []
        chain = _chain(side, row.get('value_mm'), parts)
        chains.append(chain)
        if chain['status'] == 'incomplete':
            issues.append(f"{name}尺寸链待核，分段可读 {chain['recognized_count']}/{len(parts)}，总标注和分段证据须齐全。")
        elif chain['status'] == 'mismatch':
            issues.append(f"{name}尺寸链未闭合，分段和减总标注为 {chain['difference_mm']:+} mm。")
    return dict(chains=chains, issues=issues,
                scope='仅读相邻分段线上的三至四位整数，单位暂按毫米。差额为分段和减同侧总标注。单侧闭合不代表对边一致或已实测。')
