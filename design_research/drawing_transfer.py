"""Compare case strategies without treating a reference image as a specification."""
from base64 import b64decode
from collections import Counter
from io import BytesIO

from . import visual_library

# card ids identify drawing checks, never positions or product attributes extracted from photos
ROUTES = {
    '平面图': ('A-01 P-01 P-02 EL-01', '保持原洞口，对照公私分区，试排一条避开卧室的公共动线。',
            '与原案逐一比较从入户到客厅、各卧室到共卫的路径、门扇干涉与独立出入口。'),
    '柜体设计': ('P-02 EL-03 D-06 D-07', '先固定墙和设备接口，试排另一种柜门分格与常用区位置。',
             '与原分格比较开门扫掠、抽屉拉出、取物和检修条件，检查是否增加非标五金。'),
    '材料搭配': ('F-01 EL-05 S-02', '固定原布局，分别试排同色连续面和重点墙异色分界，分界落在明确收口处。',
             '两案用相同视点、照明和实物小样，对比对缝、边料与收口数量。'),
    '效果图': ('P-01 EL-02 C-01', '固定窗位和主要视点，比较家具围合与重点照明两种调节方式。',
            '逐案核查临窗遮挡、坐姿眩光风险和通行空间，保留需要现场验证的差异。'),
    '施工节点': ('D-01 EL-05 S-02', '以本案基层重画交接剖面，另绘可拆卸收边方案。',
              '同部位对比层次、接缝、维修拆卸路径与材料适配，构造须专项确认。')
}



def _palette(preview):
    """Three frequent coarse RGB bins of the existing thumbnail, not calibrated colors."""
    if not preview or len(preview) > 2_000_000:
        return []
    try:
        from PIL import Image
        with Image.open(BytesIO(b64decode(preview, validate=True))) as photo:
            if photo.mode != 'RGB' or photo.width * photo.height > 1_000_000:
                return []
            colors = Counter(tuple((v // 32) * 32 + 16 for v in px) for px in photo.getdata())
            return ['#%02x%02x%02x' % rgb for rgb,_ in colors.most_common(3)]
    except (ValueError, OSError, ImportError):
        return []


def compare(report, *, samples=True):
    shelf = report.get('visual_library') or {}
    matches = {r['id'] for r in (report.get('plans') or {}).get('items', [])
               if not r.get('differences') and r.get('kind') != 'fallback'}
    previews = {c['id']:c.get('preview') for c in shelf.get('items', []) if c.get('id')}
    out = []
    for item in visual_library.for_model(shelf):
        cat = item['category']
        if cat not in ROUTES or any(r['category']==cat for r in out):
            continue
        if cat == '平面图' and item.get('plan_id') not in matches:
            continue
        cards, method, contrast = ROUTES[cat]
        if cat == '柜体设计' and '厨房' not in item['topics'] and '橱柜' not in item['topics']:
            cards = 'P-02 EL-02 D-06 D-07'
        row = dict(id=item['id'], category=cat, topics=item['topics'], cards=cards.split(),
                   method=method, contrast=contrast, check=item['check'],
                   limit='仅作对照试排，按本案证据取舍。不得从图片认定尺寸、性能或安装条件。')
        if samples and cat in ('效果图','材料搭配','柜体设计'):
            row['palette'] = _palette(previews.get(item['id']))
            if row['palette']:
                row['limit'] += '色块是缩略图粗略高频色，含背景及光影，不能作为材料色号或照度。'
        out.append(row)
    return out
