"""Residential drawing register and common paper/model transforms (mm)."""
from collections import Counter
from copy import deepcopy
import math
import re

import coordination_cad as co
from design_director import fingerprint
from design_research import coordination
import layout_validator as lv


def scope(q):
    basis=q.get('design_basis') or {}
    if basis.get('coordination'):
        return deepcopy(basis['coordination'])
    opt=coordination.request(dict(text='全屋施工图专业联动'))
    height=q['meta'].get('clear_height_mm')
    if isinstance(height,(int,float)) and height>0:
        opt.update(height_mm=height,height_source=q['meta'].get('height_source') or 'project')
    return opt


class Page(co.Sheet):
    """Same primitives as the coordination sheets. Native dimensions stay separate."""
    def __init__(self,number,title,subtitle,scale,x,data):
        self.number,self.title,self.subtitle,self.scale=number,title,subtitle,scale
        self.x,self.y=x,0
        self.items,self.labels,self.dims=[],[],[]
        self.links=[]
        self.refs=[]
        self._tags=Counter()
        self.box('INK','frame',9,9,402,279)
        self.line('INK','head',(16,263),(404,263))
        self.line('INK','foot',(16,33),(404,33))
        self.text('INDEX','number',16,276,number,5,32,'left')
        self.line('EDGE','v1',(51,269),(51,282))
        self.text('INK','title',57,276,title,5.5,122,'left')
        self.text('NOTE','subtitle',184,276,subtitle,2.75,173,'left')
        self.text('INDEX','scale',404,276,('1 : '+str(scale) if scale!=1 else 'NTS')+'    /    A3',2.95,41,'right')
        self.text('TRIAL','warning',16,22,'校审稿    /    禁止用于施工或下单',3.05,99,'left')
        self.text('NOTE','identity',123,22,'方案  '+data['candidate']+'     /     版本  '+data['layout_hash'][7:19],2.6,132,'left')
        self.text('NOTE','unit',285,22,'室内工程图册     /     尺寸单位  mm',2.55,75,'left')

    def unique(self,tag):
        stem=str(tag)
        self._tags[stem]+=1
        return stem if self._tags[stem]==1 else stem+'~'+str(self._tags[stem])

    def add(self,style,kind,tag,pts,text='',h=0):
        super().add(style,kind,self.unique(tag),pts,text,h)

    def dim(self,tag,p1,p2,offset,axis='x'):
        if axis not in ('x','y'):
            raise ValueError('尺寸方向错误')
        i=axis=='y'
        a,b=sorted([p1,p2],key=lambda p:p[i])
        value=(b[i]-a[i])*self.scale
        if not math.isfinite(value) or value<.5:
            raise ValueError(self.number+' 零长或无效尺寸 '+tag)
        base=[a[0],a[1]]
        base[1-i]=offset
        self.dims.append(dict(tag=self.number+'/'+self.unique(tag),points=[self.at(a),self.at(b)],
                              base=self.at(base),axis=axis,value=round(value,6)))

    def text(self,style,tag,x,y,value,h=2.5,limit=100,align='center',avoid=False):
        value=co.clean(value)
        if not value.strip():
            return
        super().text(style,tag,x,y,value,h,limit,align,avoid)


class Book:
    def __init__(self,q,*,basic=False):
        self.q=q
        self.pages=[]
        self.cursor=0
        self.version=lv.exact_layout_hash(q)
        self.basic=basic
        options=scope(q)
        if basic:
            options.update(dict.fromkeys(coordination.SCOPES,False))
        basis=dict(q.get('design_basis') or {},coordination=options)
        self.data=coordination.build(dict(q,design_basis=basis))
        self.data['layout_hash']=self.version
        self.data['candidate']=str(q['meta'].get('candidate_id','未编号'))
        self.diagnostics=[]

    def page(self,number,title,subtitle,scale):
        if not re.fullmatch('[A-Z0-9-]{1,20}',number) or any(p.number==number for p in self.pages):
            raise ValueError('图号无效或重复 '+number)
        if not 1<=scale<=2000:
            raise ValueError('出图比例无效')
        p=Page(number,title,subtitle,scale,self.cursor,self.data)
        self.cursor+=scale*460+1000
        self.pages.append(p)
        return p


def _txt(p,tag,x,y,s,h=3,w=110,c='INK'):
    p.text(c,tag,x,y,str(s),h,w,'left')


def _cover(book):
    import geometry_reviewer as gr
    q=book.q
    d=book.data
    p=book.page('G-00','住宅室内工程图册','设计深化    /    方案 '+d['candidate'],1)
    _txt(p,'line',23,233,'RESIDENTIAL     /     INTERIOR   DRAWINGS',3.5,132,'INDEX')
    _txt(p,'lead',22,204,'室内工程图册',12,148)
    _txt(p,'stage',23,178,'住宅空间   ·   专业协调与图纸校审',4,140,'NOTE')
    p.line('INK','rule',(23,154),(165,154))
    rows=[('图纸状态','设计校审稿'),('方案编号',d['candidate']),
          ('空间分区',str(len(q['rooms']))+' 个'),('家具及设备',str(len(q['placements']))+' 件'),
          ('版本识别',book.version[7:19])]
    for i,(label,value) in enumerate(rows):
        y=139-i*14
        _txt(p,'field',23,y,label,3.1,47,'NOTE')
        _txt(p,'value',74,y,value,3.5,83)
    _txt(p,'type',23,51,'请以标注为准，现场条件及设备接口待核。',3,145,'TRIAL')
    # Parallel projection from the plan's solid wall segments. No assumed compass direction.
    outline=q['envelope']['boundary_polygon']
    def oblique(x,y):
        return (.82*x-.58*y,.34*x+.49*y)
    xx,yy=zip(*(oblique(*a) for a in outline))
    k=max((max(xx)-min(xx))/191,(max(yy)-min(yy))/129)
    def xyz(a,z=0):
        x,y=oblique(*a)
        return (291+(x-(max(xx)+min(xx))/2)/k,143+(y-(max(yy)+min(yy))/2)/k+z)
    for r in q['rooms']:
        p.poly('LIGHT','base',[xyz(a) for a in r['polygon']])
    for item in q['placements']:
        p.poly('EDGE','furn',[xyz(a) for a in lv.build_placement_obb(item)])
    for wall,a,b in gr.solid_segments(q):
        p.line('NOTE','base',xyz(a),xyz(b))
        p.line('INK','top',xyz(a,19),xyz(b,19))
        for v in (a,b):
            p.line('EDGE','side',xyz(v),xyz(v,19))
    _txt(p,'caption',206,51,'空间关系示意    /    依据本版平面投影，竖向仅作示意',2.8,173,'NOTE')
    return p


def _table(p,heads,widths,rows,notes):
    x0,y=19,247
    spacing=min(10.6,178/max(len(rows),1))
    p.line('INK','top',(x0,y+9),(401,y+9))
    for i,row in enumerate([heads,*rows]):
        x=x0
        for j,(value,width) in enumerate(zip(row,widths)):
            _txt(p,f'cell{i}/{j}',x+2,y,str(value),2.9 if i else 3.1,width-4,
                 'INDEX' if not i or not j else 'INK' if j==1 else 'NOTE')
            x+=width
        p.line('EDGE' if not i else 'LIGHT','rule',(x0,y-5.1),(401,y-5.1))
        y-=spacing
    for i,line in enumerate(notes):
        _txt(p,'note',21,54-10*i,line,2.75,377,'NOTE' if i else 'TRIAL')


def _schedule(b,code,title,heads,widths,rows,notes):
    if not rows:
        return
    chunks=math.ceil(len(rows)/18)
    stride=math.ceil(len(rows)/chunks)
    for start in range(0,len(rows),stride):
        num=start//stride+1
        number=code+('-'+str(num) if num>1 else '')
        p=b.page(number,title,f'共 {len(rows)} 项    /    {num}   ·   {chunks}',1)
        _table(p,heads,widths,rows[start:start+stride],notes)


NAMES={'sofa':'沙发','coffee_table':'茶几','shoe_cabinet':'鞋柜','tv_cabinet':'电视柜',
       'bed':'床','wardrobe':'衣柜','nightstand':'床头柜','desk':'书桌','desk_chair':'书椅',
       'cabinet':'柜体','shower':'淋浴区','washer':'洗衣机','basin':'洗面盆','toilet':'坐便器',
       'kitchen':'操作台','sink':'洗涤盆','fridge':'冰箱','dining_table':'餐桌','bench':'长凳',
       'dining_chair':'餐椅','bookcase':'书柜','washing_machine':'洗衣机'}


def _num(v):
    return str(round(v)) if isinstance(v,(int,float)) and not isinstance(v,bool) else '待核'


def schedules(b):
    q=b.q
    rooms={r['id']:r.get('name') or r['id'] for r in q['rooms']}
    holes=[]
    import geometry_reviewer as geo
    for o in q['envelope'].get('openings',[]):
        kind=o.get('type','')
        name='窗' if kind=='window' else '门' if 'door' in kind else '洞口'
        linked=[r for r in q.get('connections',[]) if r.get('opening_id')==o['id']]
        spaces=list(dict.fromkeys(rooms[k] for link in linked for k in
                       (link.get('from_room'),link.get('to_room')) if k in rooms))
        span=math.dist(*geo.opening_span(o))
        action={'retain':'保留','new':'新增','demolish':'拆除'}.get(o.get('action'),'待核')
        holes.append((o['id'],name,action,_num(span),_num(o.get('height_mm')),
                      _num(o.get('sill_mm')) if name=='窗' else '—',' / '.join(spaces) or '对照平面'))
    _schedule(b,'S-01','门窗与洞口表',['编号','类别','状态','图面宽','洞高','窗台高','关联分区'],
        [42,38,40,53,48,49,112],holes,['门扇宽取铰点至锁边，窗与其他开口取图示跨度。现场洞宽、安装缝及完成面关系另核。',
         '保留与拆改以确认后的原始测绘和改造设计为准。'])
    furniture=[]
    for p in q['placements']:
        dims=p['size_mm']
        furniture.append((p['id'],rooms.get(p.get('room_id'),'待核'),NAMES.get(p['category'],p['category']),
                          *(_num(dims.get(k)) for k in ('width','depth','height')),
                          '固定条件待核' if p.get('fixed') else '布置外廓'))
    _schedule(b,'S-02','家具与设备明细',['编号','分区','名称','宽','深','高','定位依据'],
        [43,68,76,44,44,44,63],furniture,['编号与本版平面一一对应。宽深为物体自身尺寸，旋转不交换字段。',
            '以设备技术资料核实接口、开孔、散热及维护空间。此表不含临时建议的试放家具。'])
    floors=[]
    for r in b.data['floors']:
        floors.append((r['room_id'],rooms.get(r['room_id'],'待核'),' × '.join(map(_num,r['tile_mm'])),
                       f"{r['area_m2']:.2f}",r['full_count'],r['cut_count'],'待定样'))
    _schedule(b,'S-03','地面饰面排版统计',['分区','名称','试排规格','分区面积 m²','整格','裁格','材质及色号'],
              [43,71,65,66,41,41,55],floors,['统计范围限本版有效分区，面积按分区轮廓计算。整格与裁格数不作为采购数量。',
              '材质、厚度、基层、缝宽、方向、损耗及收口须另行核定。'])
    points=[]
    for v in b.data['points']:
        x,y=v['xy_mm']
        points.append((v['id'],v['label'],rooms.get(v.get('room_id'),'待核'),_num(x),_num(y),_num(v['height_mm']),
                       '点位卡' if v['source']=='card' else '试排','、'.join(v['links']) or '待核'))
    _schedule(b,'S-04','专业点位对照表',['点号','类别','分区','模型 X','模型 Y','标高','来源','服务对象'],
              [42,40,58,46,46,39,41,70],points,['坐标采用本版户型模型原点，表中试排点位仅用于空间校核，不是现场放样依据。',
              '设备服务关系和安装面以经核定的专业资料为准。'])


def _notes(b):
    from collections import defaultdict
    q=b.q
    issues=defaultdict(list)
    for w in q['envelope'].get('walls',[]):
        if w.get('status')!='confirmed':
            issues['复尺','原始墙线的部位、厚度和定位基准尚需核实。'].append(w['id'])
        if w.get('action')=='demolish' and w.get('is_load_bearing') is not False:
            raise ValueError(w['id']+' 拆除缺少结构依据')
    for o in q['envelope'].get('openings',[]):
        if o.get('height_mm') is None or (o.get('type')=='window' and o.get('sill_mm') is None):
            issues['洞口','补充顶部、底部和完成面标高关系。'].append(o['id'])
    for r in b.data['issues']:
        issues['风险' if r['status']=='risk' else '专业待核',r['detail']].extend(r['objects'])
    if any(p['source']=='trial' for p in b.data['points']):
        issues['机电','试排点位缺少安装确认，需结合实墙、回路与设备核对。'].extend(
            p['id'] for p in b.data['points'] if p['source']=='trial')
    for row in q.get('pending_verify',[]):
        if isinstance(row,dict):
            issues['项目待核',str(row.get('reason') or row.get('parameter') or '见专业复核记录')].append(str(row.get('object_id') or '项目'))
    for c in q.get('use_review',{}).get('checks',[]):
        if c['status']=='blocked':
            issues['使用空间',c.get('reason','使用空间待核')].append(c['id'])
    for c in q.get('scene_review',{}).get('checks',[]):
        if c['status']=='conflict':
            issues['使用空间',c.get('reason','多人使用待核')].extend(c.get('objects',[]))
    for (kind,reason),objects in issues.items():
        b.diagnostics.append(dict(kind=kind,reason=reason,objects=list(dict.fromkeys(objects))))
    p=b.page('G-02','设计说明与制图依据','资料范围    /    制图约定    /    专业接口',1)
    opts=b.data['options']
    groups=[
        ('01    图纸依据',[
           '本册依据同一版室内平面、家具清单及本次提供的专业资料生成。',
           '原始图来源  '+str(q['meta'].get('source_kind') or '项目底图'),
           (q['meta'].get('scale_calibration') or {}).get('basis_source') or '比例及尺寸基准以本版户型记录为准。',
           '不同尺寸链应先核对起止基准，冲突处不得直接取平均值。']),
        ('02    使用范围',[
           '本册用于室内设计与专业协调。正式施工、下单及加工须另行核准。',
           '图面定位以标注为准。严禁以屏幕或纸面缩放比例反推现场尺寸。',
           '尺寸为毫米，立面标高按图示单位，面积为平方米，NTS 表示不按比例。',
           '分区轮廓用于布置和索引，不代表新建实墙或拆除许可。']),
        ('03    空间与材料',[
           '模型原点与坐标轴沿用本版底图，图纸上下方向不代表实际朝向。',
           '展开高度参考值  '+_num(opts.get('height_mm'))+' mm，现场净高、梁底和完成面须分开核对。',
           '地面排版和饰面分格供设计比选，材料样板及构造厚度另核。',
           '柜体净尺寸、五金及设备开孔以复尺和厂家深化成果为准。']),
        ('04    专业接口',[
           '图面机电符号用于定位核对，试排点位与已提供点位分列。',
           '控制关系不表示实际布线路径，给排水接口和检修净空另核。',
           '专业系统计算、结构变更和专项施工做法须由相应专业核定。',
           '经核定的现场条件发生变化时，应同步修订关联图纸及清单。'])]
    for n,(title,lines) in enumerate(groups):
        x,y=21+(n%2)*195,241-(n//2)*105
        _txt(p,'h',x,y,title,4.8,174,'INDEX')
        p.line('EDGE','rule',(x,y-9),(x+178,y-9))
        for i,line in enumerate(lines):
            _txt(p,'body',x,y-24-i*17,line,3,177,'INK')
    rows=[]
    for issue in b.diagnostics:
        items=issue['objects']
        for n in range(0,max(1,len(items)),6):
            rows.append((issue['kind'],'、'.join(items[n:n+6]) or '全案',issue['reason']))
    _schedule(b,'G-03','专项复核清单',['类别','涉及对象','复核事项'],[48,110,224],rows,
              ['各项均为本版审图提示。缺资料不自动转为已确认，更新模型后按新版本重新出图。'])


def _index(book,pages):
    size=40
    n=max(1,math.ceil((len(pages)+1)/size))
    while math.ceil((len(pages)+n)/size)>n:
        n+=1
    size=2*math.ceil((len(pages)+n)/(2*n))
    indexes=[book.page('G-01'+('-'+str(i+1) if i else ''),'图纸目录',
                       f'图号按专业排列    /    索引 {i+1}   ·   {n}',1) for i in range(n)]
    book.pages=[pages[0],*indexes,*pages[1:]]
    for i,p in enumerate(indexes):
        for col in (0,1):
            x=19+col*195
            start=i*size+col*(size//2)
            for j,row in enumerate([None,*book.pages[start:start+size//2]]):
                y=248-j*9.55
                if row and row.number!=p.number:
                    p.links.append((row.number,(x,y-4.6,x+185,y+4.6)))
                cells=(['页次','图号','图名','比例'] if not row else
                       [f'{start+j:02}',row.number,row.title,('1 : '+str(row.scale)) if row.scale!=1 else 'NTS'])
                for m,(dx,w,value) in enumerate(zip([2,23,60,157],[18,34,95,27],cells)):
                    _txt(p,'entry',x+dx,y,value,3 if j else 2.8,w,'INDEX' if m==1 or not j else 'INK')
                p.line('LIGHT','rule',(x,y-4.7),(x+185,y-4.7))
        _txt(p,'count',21,43,'本册共 '+str(len(book.pages))+' 张，图号与 DWG 打印布局对应。PDF 点击图名跳转，点击右下页码返回目录。',2.65,340,'NOTE')
    for i,p in enumerate(book.pages,1):
        p.text('INDEX','folio',403,22,f'{i:02}   /   {len(book.pages):02}',3.1,37,'right')
        if p.number!='G-01':
            idx=0 if p in indexes else (i-1)//size
            p.links.append((indexes[idx].number,(364,13,406,30)))
    book.sheet_ids=tuple(p.number for p in book.pages)


def build(q,*,basic=False):
    import atlas_plans,atlas_details,atlas_trades,atlas_sections
    if not q.get('rooms') or not q.get('placements') or not q.get('envelope',{}).get('boundary_polygon'):
        raise ValueError('整册出图需要有分区、家具和轮廓的完整户型')
    if q.get('unplaced_items') or q.get('unresolved_routes') or q.get('validation',{}).get('hard_conflicts'):
        raise ValueError('当前布局仍有未解决的冲突或未落位项目')
    b=Book(q,basic=basic)
    _cover(b)
    atlas_plans.draw(q,b)
    atlas_trades.draw(q,b)
    if not basic:
        import atlas_wallsets,atlas_nodes,atlas_services,atlas_basin
        atlas_details.draw(q,b)
        if b.data['options'].get('elevations'):
            atlas_sections.draw(q,b)
            atlas_wallsets.draw(q,b)
        atlas_nodes.draw(q,b)
        atlas_services.draw(q,b)
        atlas_basin.draw(q,b)
        import atlas_craft
        atlas_craft.draw(b)
    schedules(b)
    _notes(b)
    order='G A P F C E W M EL D J S'.split()
    import atlas_navigation
    atlas_navigation.link(b,order)
    pages=sorted(b.pages,key=lambda p:order.index(p.number.partition('-')[0]))
    _index(b,pages)
    if lv.exact_layout_hash(q)!=b.version:
        raise ValueError('制图过程改变了户型数据')
    return b
