"""Millimetre elevations common to intake, 3D projection and wall finishes."""


def clear_height(meta):
    """A missing height stays unknown. The downstream views have separate defaults."""
    value = meta.get('clear_height_mm')
    if value is not None and (type(value) not in (int, float) or not 1500 <= value <= 8000):
        raise ValueError('当前三维与立面联动支持 1500 至 8000 毫米的室内净高，请核对单位。')
    return value


def heights(op, clear_height_mm=None):
    """Return sill, opening height and head without changing the source.

    A door or open passage with a stated height is floor-referenced unless an
    explicit threshold is supplied. Never apply that assumption to a window.
    """
    label = op.get('id') or '洞口'
    sill, h, head = (op.get(k) for k in ('sill_mm', 'height_mm', 'head_mm'))
    for name, value in (('底高', sill), ('高度', h), ('顶高', head)):
        if value is not None and (type(value) not in (int, float) or not 0 <= value <= 10000):
            raise ValueError(f'{label} 的{name}不在可用范围，请核对毫米值。')

    if sill is None and op.get('type') in ('door', 'opening') and (h is not None or head is not None):
        sill = 0
    if sill is not None and h is not None:
        if head is not None and abs(sill + h - head) > 1e-6:
            raise ValueError(f'{label} 的底高加高度与洞口顶高不符。')
        head = sill + h
    elif head is not None and sill is not None:
        h = head - sill
    elif head is not None and h is not None:
        sill = head - h
    if (sill is not None and sill < 0) or (h is not None and h <= 0) or (head is not None and head <= 0):
        raise ValueError(f'{label} 的洞口底高不得为负，顶高须高于底高。')

    limit = clear_height_mm if clear_height_mm is not None else 10000
    if ((sill is not None and sill >= limit) or (head is not None and head > limit + 1e-6)
            or (h is not None and h > limit + 1e-6)):
        raise ValueError(f'{label} 的洞口标高与室内净高或模型范围不符，请核对数据。')
    return dict(sill_mm=sill, height_mm=h, head_mm=head)
