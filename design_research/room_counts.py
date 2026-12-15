"""Read explicit room quantities independently of the image/geometry stack."""
import re
import unicodedata

_NUMBER = r'[一二两三四五六七八1-8]'
_COUNTS = {
    'beds': (r'(?:[间个]\s*)?卧(?:室)?|居(?:室)?(?!住|民|家)|室(?!内|外)|房(?!间|门|屋|产|型|多用|两用)', '卧室'),
    'baths': (r'(?:[个间]\s*)?卫生间|卫(?!生|浴)', '卫生间'),
}
_REJECTED = re.compile(
    r'(?:不要|不做|不需要|不想|避免|放弃|取消|排除)\s*(?:做成|改成|保留|做|改为)?'
    rf'(?:\s*{_NUMBER}\s*(?:室|卧室?|房|居室?|厅|卫)){{0,2}}$')


def counts(text):
    """Read the latest explicit bedroom and bath counts independently, including feedback."""
    text = unicodedata.normalize('NFKC', text)
    out = {}
    for label, (unit, noun) in _COUNTS.items():
        num = _NUMBER if label == 'beds' else r'(?:' + _NUMBER + r'|双|单)'
        pattern = (rf'(?<![第\d.零一二两三四五六七八九十百])({num})\s*(?:{unit})'
                   rf'|{noun}(?:数量)?\s*(?:改成|调整为|改为|改|保留|只留|留|要|为|共|还是)?\s*({_NUMBER})\s*[个间](?=$|[\s、,。.!?;])')
        for m in re.finditer(pattern, text):
            before = text[max(m.start()-24, 0):m.start()].rstrip()
            if before.endswith('第') or _REJECTED.search(before):
                continue
            word = m[1] or m[2]
            word = {'两':'二','双':'二','单':'一'}.get(word,word)
            out[label] = int(word) if word.isdecimal() else '一二三四五六七八'.index(word)+1
    return out
