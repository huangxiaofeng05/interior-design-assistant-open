"""Shape and wall descriptors in a normalized image plane. No real-world scale implied."""
from pathlib import Path
from PIL import Image, ImageFilter, ImageStat

VERSION='resplan-grid-1'
SIZE=160
GRID=20
INDEX=Path(__file__).resolve().parent.parent/'research-data'/'resplan-v1.sqlite3'


def descriptor(mask,wall):
    if not wall.getbbox():
        raise ValueError('missing wall ink')
    if mask is not None:
        area=ImageStat.Stat(mask).mean[0]/255
        if not .25<area<=1:
            raise ValueError('invalid mask')
        shape=mask.resize((GRID,GRID),Image.Resampling.BOX).tobytes()
    else:
        shape=bytes(GRID*GRID)
    ink=wall.filter(ImageFilter.GaussianBlur(2)).resize((GRID,GRID),Image.Resampling.BOX)
    return shape+ink.tobytes()
