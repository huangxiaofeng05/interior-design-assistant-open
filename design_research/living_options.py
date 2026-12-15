"""Recompose an unbound coffee table and sofa without changing their viewing axis."""
import re

import space_planner as sp
from house_bridge import avoidance
from . import home_moves as hm, plan_variants as pv


def proposals(brief,q):
    from design_director.day_repair import _bound
    text='。'.join([brief.get('text',''),*brief.get('feedback_constraints',[])])
    rooms={r['id']:r for r in q['rooms']}
    fixed=_bound(brief,q)
    windows=avoidance._windows(q)
    for rid,kind,sofa,group,box in pv._groups(brief,q,text):
        if kind!='sofa' or len(group)!=2 or hm._locked(text,rooms[rid],kind,group):
            continue
        if any(p.get('group_id') or p['id'] in fixed or p.get('rotation_deg',0)%90 for p in group):
            continue
        table=next(p for p in group if p is not sofa)
        normal=pv.AXES.get(sofa.get('front_axis'))
        if not normal or re.search('茶几居中|茶几对中|沙发中线|茶几与沙发对齐',text):
            continue
        nx,ny=sp._turn(*normal,sofa.get('rotation_deg',0))
        axis=1 if abs(nx)>.5 else 0
        cross=1-axis
        seat=hm._box(sofa)
        top=hm._box(table)
        def centre(bounds,i):
            return (bounds[i]+bounds[i+2])/2
        if (centre(top,cross)-centre(seat,cross))*(nx,ny)[cross]<=0:
            continue
        room=sp._bbox(sp._room(q,sofa))
        length=seat[axis+2]-seat[axis]
        offset=centre(top,axis)-centre(seat,axis)
        # Keep the whole table in front of the seat and near its centre.
        span=min(.20*length,(length-(top[axis+2]-top[axis]))/2)
        if span<=0 or abs(offset)>span:
            continue
        edges=[room[axis+2]-seat[axis+2],seat[axis]-room[axis]]
        for sign,space in sorted(zip((1,-1),edges),key=lambda t:-t[1]):
            for portion in (.45,0):
                slide=round(max(0,space-hm.SOFA_MARGIN)*portion/10)*10*sign
                move=slide+sign*span-offset
                if abs(move)<150:
                    continue
                edits=hm._shift([sofa,table],axis,[slide,move])
                if hm._screen(q,edits,windows):
                    name=rooms[rid].get('name') or rid
                    yield dict(kind='regroup',title=name+('沙发与茶几错位重排' if slide else '茶几沿沙发调整'),
                               edits=edits)
