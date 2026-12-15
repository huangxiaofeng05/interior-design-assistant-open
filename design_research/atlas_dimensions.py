"""Read-only arithmetic checks on the workbench's millimetre dimension register."""
from collections import Counter, defaultdict
import math
import re
from sys import float_info


# Same numeric tolerances as atlas_cad._dimension. They are not site tolerances.
_EPS = 0.01
_DISPLAY = 0.500001
_PLAN = re.compile(r'chain([xy])(-?1)/(\d+)')
_CENTRE = re.compile(r'centre-([01])-(\d+)')
_SECTION = re.compile(r'(cab-depth|clearance|bed-span|combined|target|shortfall)(~[1-9]\d*)?')
_PARTS = ('cab-depth', 'clearance', 'bed-span')


def _integer_label(value):
    if isinstance(value, str):
        digits = value.strip()
        if not digits.isascii() or not digits.isdigit() or len(digits) > float_info.max_10_exp + 1:
            return None
        value = int(digits)
    return value if type(value) is int and 0 <= value <= float_info.max else None


def _read(reg, result):
    """Reject ambiguous identifiers instead of keeping the last measurement."""
    errors, warnings = result['errors'], result['warnings']
    rows = reg.get('measurements')
    if rows is None:
        warnings.append('未附逐条标注回读，不能凭目录数量判断尺寸是否闭合。')
        return {}
    if not isinstance(rows, list):
        errors.append('逐条标注回读格式错误。')
        return {}
    result['count'] = len(rows)
    if 'dimensions' in reg and reg['dimensions'] != len(rows):
        errors.append('标注回读数量与整册登记数不符。')
    seen, counts, data = set(), Counter(), {}
    for i, row in enumerate(rows, 1):
        key = row.get('id') if isinstance(row, dict) else None
        if not isinstance(key, str) or not key.strip():
            errors.append(f'第 {i} 条标注缺少标识。')
            continue
        key = key.strip()
        counts[key.partition('/')[0]] += 1
        if key in seen:
            errors.append(f'{key} 标注编号重复。')
            data.pop(key, None)
            continue
        seen.add(key)
        mm = row.get('mm')
        if type(mm) not in (float, int) or not 0 < mm <= float_info.max:
            errors.append(f'{key} 底层尺寸须为有限正数。')
            continue
        display = _integer_label(row.get('display'))
        if row.get('display') is None:
            warnings.append(f'{key} 缺少标注文字，仅核底层尺寸。')
        elif display is None:
            errors.append(f'{key} 回读标注不是有效的毫米整数。')
        elif abs(display - mm) > _DISPLAY:
            errors.append(f'{key} 标注文字 {display} 与底层尺寸 {mm:g} mm 不符。')
            display = None
        data[key] = (mm, display)
    for sheet in reg.get('sheets') or []:
        if isinstance(sheet, dict) and 'dimensions' in sheet and isinstance(sheet.get('id'), str):
            code = sheet['id']
            if sheet['dimensions'] != counts[code]:
                errors.append(f'{code} 标注回读数量与本页登记数不符。')
    return data


def _closure(name, parts, total, result):
    """Compare the exact and displayed sums independently against their own datum."""
    try:
        summed = math.fsum(p[0] for p in parts)
    except OverflowError:
        result['errors'].append(f'{name} 分段合计溢出。')
        return dict(closed=None)
    delta = summed - total[0]
    closed = abs(delta) <= _EPS
    printed = None if any(p[1] is None for p in parts) else sum(p[1] for p in parts)
    diff = None if None in (printed, total[1]) else printed - total[1]
    rounding = closed and diff not in (None, 0)
    if not closed:
        result['errors'].append(f'{name} 底层尺寸不闭合，分段和减总长为 {delta:+.6f} mm。')
    elif rounding:
        result['warnings'].append(f'{name} 底层闭合，显示取整后分段和 {printed} 与总注 {total[1]} 相差 {diff:+d} mm。')
    return dict(sum_mm=round(summed, 6), total_mm=round(total[0], 6), delta_mm=round(delta, 6),
                display_sum_mm=printed, display_total_mm=total[1], display_delta_mm=diff,
                closed=closed, rounding_only=rounding)


def _section(sheet, suffix, values, result):
    name = f'{sheet}/combined{suffix}'
    row = dict(id=name, sheet=sheet, suffix=suffix, closed=None)
    row.update({k.replace('-', '_')+'_mm': round(values[k][0], 6) if k in values else None
                for k in (*_PARTS, 'combined', 'target')})
    if all(k in values for k in (*_PARTS, 'combined')):
        row.update(_closure(name, [values[k] for k in _PARTS], values['combined'], result))
    else:
        result['warnings'].append(f'{name} 剖面分项或合计未齐，未推算缺失尺寸。')
    row.update(shortfall_mm=None, margin_mm=None, target_met=None,
               reported_shortfall_mm=round(values['shortfall'][0], 6) if 'shortfall' in values else None)
    if 'target' not in values or 'clearance' not in values:
        result['warnings'].append(f'{name} 净距或试算目标缺项，无法核算差额。')
        return row
    margin = values['clearance'][0] - values['target'][0]
    gap = max(0., -margin)
    row.update(shortfall_mm=round(gap, 6), margin_mm=round(margin, 6), target_met=round(gap, 6) == 0)
    if not row['target_met']:
        result['warnings'].append(f"{name} 柜床净距比本案试算目标少 {row['shortfall_mm']} mm，需核使用条件。")
    if 'shortfall' in values:
        # This label denotes a deficit, never excess clearance.
        diff = values['shortfall'][0] - gap
        row['shortfall_delta_mm'] = round(diff, 6)
        if abs(diff) > _EPS:
            result['errors'].append(f'{sheet}/shortfall{suffix} 差额错标，按未取整净距计算应为 {gap:.6f} mm。')
        else:
            labels = [values[k][1] for k in ('target', 'clearance', 'shortfall')]
            if None not in labels and labels[0] - labels[1] != labels[2]:
                result['warnings'].append(f'{sheet}/shortfall{suffix} 底层差额正确，显示取整后相减与差额标注不同。')
    return row


def check_dimensions(reg):
    """Check independently tagged spans. Never combine different sheets or axes."""
    result = dict(errors=[], warnings=[], chains=[], sections=[], count=0,
                  scope='仅核回读清单的毫米运算。差值为分段和减总长，净距余量为实际减试算目标。不能替代复尺。')
    data = _read(reg, result)
    groups, sections = defaultdict(dict), defaultdict(dict)
    for key, value in data.items():
        sheet, _, tag = key.partition('/')
        if match := _PLAN.fullmatch(tag):
            axis, side, pos = match.groups()
            # Both sides of this sheet's envelope share the total drawn on the positive side.
            total = sheet + '/total' + axis + '1'
            own = sheet + '/total' + axis + side
            if own in data:
                total = own
            label = key.rsplit('/', 1)[0]
        elif match := _CENTRE.fullmatch(tag):
            num, pos = match.groups()
            axis = 'xy'[int(num)]
            total = sheet + '/' + 'wh'[int(num)]
            label = key.rsplit('-', 1)[0]
        elif match := _SECTION.fullmatch(tag):
            field, suffix = match.groups()
            sections[sheet, suffix or ''][field] = value
            continue
        else:
            continue
        groups[sheet, label, axis, total][pos] = value

    for (sheet, label, axis, total), parts in sorted(groups.items()):
        row = dict(id=label, sheet=sheet, axis=axis, total_id=total, segments=len(parts), closed=None)
        if total not in data or set(parts) != {str(i) for i in range(len(parts))}:
            result['warnings'].append(f'{label} 分段编号不连续或缺少同基准总长，未判定闭合。')
        else:
            row.update(_closure(label, list(parts.values()), data[total], result))
        result['chains'].append(row)

    # Page.unique numbers repeated tags individually. A tiny segment can be
    # omitted in one cut, shifting later occurrences of that field on the page.
    per_sheet = Counter(sheet for sheet, _ in sections)
    fields = Counter((sheet, field) for (sheet, _), values in sections.items() for field in values)
    for (sheet, suffix), values in sorted(sections.items()):
        for field in (*_PARTS, 'target', 'combined'):
            if field in values and fields[sheet, field] != per_sheet[sheet]:
                del values[field]
                result['warnings'].append(f'{sheet}/{field}{suffix} 多剖面标注次数不一致，待核归属。')
        result['sections'].append(_section(sheet, suffix, values, result))
    return result
