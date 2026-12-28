from pathlib import Path
import sys,json,csv,uuid,copy,subprocess as sp
from PIL import ImageFont
b=Path(__file__).resolve().parent
sys.path.insert(0,str(b.parents[1]/'DeepSeek开发现场/开发交付/VideoFlow2'))
import draft
rows=list(csv.DictReader(open(b/'记录.csv',encoding='utf-8-sig')))
names=['','外企寒假双栏','外企实习专场','大湾区人才会','加州双选会','江浙沪人才会']
def us(t):return round(1000000*t)
def write(p,obj):p.write_text(json.dumps(obj,ensure_ascii=False,indent=1),encoding='utf8')
def read(p):return json.loads(p.read_text(encoding='utf-8-sig'))
def begin(i):
 global sc,D,I,S,E,slide
 I=i;S=0;slide=None
 sc=read(b/f'初稿/auto{i}/scene.json')
 D=E=sc['canvas']['duration_us']/1e6
 sc.update(id=rows[i-1]['任务号'],base_rev='v25-'+rows[i-1]['SHA256'][:12],styles={},slots=[],media=[],meta={'source':rows[i-1]['原片']})
 for x in sc['audio']:x['path']=str((b/f'初稿/auto{i}_素材'/x['path']).resolve())
def plate(name,start=0,end=None):
 sc['media'].append(dict(name=name,path=str(b/'素材'/(name+'.mp4')),start_us=us(start),duration_us=us(end or D)-us(start)))
K='101010';W='ffffff';R='b41a21';G='12a975';Y='ffdf00'
fonts=[ImageFont.truetype('C:/Windows/Fonts/msyh'+q+'.ttc',100) for q in ('','bd')]
def add(role,txt,y,size,c=K,x=270,width=514,start=None,end=None,bold=True,left=False,stroke=None,fade=0,accent=None,under=False):
 s=S if start is None else start;e=E if end is None else end
 z=len(sc['slots'])+1;sid=f'T{z:03}'
 length=fonts[int(bold)].getlength(txt)/100
 size=min(size,width/length)
 w=size*length
 if left:x+=w/2
 w=min(2*min(x,540-x),max(w+3,width if not left else w+3))
 l=max(0,round(2*x-w));r=min(1080,round(2*x+w))
 runs=[];cuts=[0,len(txt)]
 if accent:
  a=txt.index(accent[0]);cuts=sorted(set(cuts+[a,a+len(accent[0])]))
 for j,(u,v) in enumerate(zip(cuts,cuts[1:])):
  st=sid+str(j)
  stl=dict(font_ref='DEFAULT',size_jy=round(size/4.8,3),bold=bold,fill='#'+(accent[1] if accent and u==a else c),letter_spacing=0,line_spacing=0,underline=under)
  if stroke:stl.update(stroke_fill='#'+stroke,stroke_width=30)
  sc['styles'][st]=stl;runs.append(dict(id='r'+str(j),style_id=st,range=[u,v]))
 keys=[]
 def key(t,p,v):keys.append(dict(t_us=us(t),prop=p,value=round(v,5)))
 if fade:key(s,'alpha',0);key(s+fade,'alpha',1)
 if slide is not None:
  for t,shift in movements(slide):key(t,'position_x',x/270-1+shift)
 if I==1 and role.startswith(('01','02')):
  if s==0:key(7.42,'alpha',1);key(e,'alpha',0)
  else:key(s,'alpha',0);key(8.08,'alpha',1)
 sc['slots'].append(dict(slot_id=sid,role=role,source_text=txt,z=z,span_us=[us(s),us(e)],box_px=[l,max(0,round(2*y-size*1.2)),r,min(1440,round(2*y+size*1.2))],anchor='center',max_lines=1,safe_width_px=r-l,runs=runs,keys=keys))
def movements(j):
 a=[]
 if j:
  t=[0,2.3,4.8][j]
  a.extend((t+x,d) for x,d in [(0,2.15),(.10,1.07),(.2,.55),(.35,.20),(.5,.06),(.75,0)])
 if j<2:
  t=[2.3,4.8][j]
  a.extend((t+x,d) for x,d in [(0,0),(.10,-1.13),(.20,-1.72),(.35,-2.16)])
 return a
def subs(ts,lines):
 for k,(t,u,line) in enumerate(zip(ts,ts[1:]+[D],lines.split('|'))):
  add('字幕%02d'%(k+1),line,563 if I==1 else 408,31 if I==1 else 29,'fff7be' if I==1 else Y,start=t,end=u,stroke='a00708' if I==1 else '000000')
def one():
 global S,E
 begin(1);plate('名单')
 add('主标题','12月第三周外企寒假实习爆了',47,37,R,width=486)
 add('声明','*仅提供就业指导，不代招岗位',700,11,'cccccc',bold=False)
 data=['''LVMH集团 27-29届-上海/远程实习 品牌/公关,视觉设计,商业分析
微软 27-29届-上海/远程实习 大模型算法,AI产品经理,AI运营
施耐德 27-29届-上海/远程实习 电气/电子工程,开发,机械工程
联合国ICEE 27-29届-北上/远程实习 新媒体,政策研究,国际文化交流
安永 27/28届-北上广/远程实习 审计,咨询,数据分析
Garena 27届-上海/远程实习 市场营销,游戏运营,原画
克鲁勃 27/28/29届-日常实习 销售运营,市场,开发
方达医药 27/28届-日常实习 生物分析,化学研发,实验
毕马威 27/28届-常规实习 审计,技术咨询,风险咨询
艾昆纬 27届-日语药物警戒 日语药物警戒
英伟达 28届-春季实习 开发,芯片架构
中金公司 27/28届-日常实习 投行,行研（医药组…）,量化
拳头游戏 27/28届-日常实习 游戏策划,游戏动画,游戏插画
芒果tv 27/28届-日常实习 新媒体运营,内容策划,编导,广告策划''','''壳牌 28届-暑期实习 战略,市场,数字化
汇丰银行 28届-暑期实习 环球支付,财富管理,对公
索尼 27/28届-日常实习 VLM应用,Unity,交互
特斯拉 27/28届-T-STAR项目 工程研发,生产运营,IT
SRC 27/28届-日常实习 安全运营,漏洞审核,风控
斯堪尼亚 27届-日常实习 研发助理,网络安全,物流
法国贝德玛 28/29届-日常实习 视觉设计,电商投放,人事
谷歌 28届-实习计划 业务,软件工程,AI研究
罗氏制药 27/28/29届-日常实习 市场营销,生产,HR
惠普 27/28届-日常实习 机器学习,技术写作,供应链
索尼音乐 27/28届 音乐策划,音乐运营
复旦大学 27/28届-上海/远程实习 商业数据,大模型研究与应用,生物医学AI
Shopee 28届-转正实习 跨境电商运营,数据分析,商业分析
网易互娱 28届-实习可转正 游戏策划,美术设计,游戏运营''']
 for j,table in enumerate(data):
  S,E=[(0,7.77),(7.77,D)][j];p=f'0{j+1}_'
  add(p+'副标题',['27-29届可远程｜英语好的抓紧冲！','27-29届｜英语好的抓紧冲'][j],107,26,'540f13',width=439)
  for x,t in [(24,'外企寒假实习'),(294,'在招岗位')]:add(p+'表头','▼ '+t,167,17,x=x,width=140,left=True,accent=('▼',R))
  for k,line in enumerate(table.splitlines()):
   company,desc,job=line.split();y=203.5+35.4*k
   add(p+f'企业{k+1:02}',company+'（'+desc+'）',y,14.2,'646464',24,248,bold=False,left=True,accent=(company,K))
   add(p+f'岗位{k+1:02}',job,y,14.2,'646464',293,234,bold=False,left=True)
 subs([0,2,3.417,4.708,6.208,7.542,8.958,9.875,11.125,12.333],'12月新增不少外企寒假实习岗位，|面向27-29届，|部分支持远程办公。|实习背书含金量高，|表现优异可争取转正，|提前积累实习经历，|为春招做好准备，|留学生敲【00】，|国内学生敲【22】，|帮你匹配合适寒假实习')


def two():
 global S,E,slide
 begin(2)
 for j,items in enumerate([['玛氏 电商运营|市场营销|供应链','谷歌 大数据|java开发|产品经理','欧莱雅 市场品牌|化妆品研发|商业分析','迪奥 市场|服装设计|插画'],['辉瑞 营养|市场咨询|生物统计','西门子 嵌入式开发|机械工程','雅诗兰黛 市场品牌','Apple 数据分析'],['英伟达 芯片设计|集成电路|数字IC','施耐德 产品管理|工业自动化','艾昆纬 数据分析|医疗咨询','高盛 资产管理|风险管理|投行']]):
  slide=j;S,E=[(0,2.65),(2.3,5.15),(4.8,8.7)][j];p=f'0{j+1}_'
  plate('品牌'+str(j),S,E)
  for t,x,w in [('留学生',100,149),('外企',235,105),('实习/项目',407,220)]:add(p+'标题',t,55,49,W if x==235 else K,x,w)
  add(p+'副标题','海本/海硕｜不限经验｜短期实习',127,21,K,237,320)
  add(p+'时间','寒/暑假',127,21,W,450,80)
  for k,item in enumerate(items):
   name,job=item.split();y=[197,322,446,570][k];q=p+chr(k+65)
   add(q+'企业',name,y,21,x=214,width=100,left=True)
   add(q+'标签','远程可做',y,15,K,357,78,bold=False)
   add(q+'方向',job.replace('|',' | '),y+34,14.5,'303532',214,297,bold=False,left=True)
   add(q+'特点',['★ 导师带教、可视化成果、推荐信','★ 推荐信、接受0经验、项目实战','★ 可视化成果、导师带教、背景提升','★ 推荐信、项目实战、导师带教'][k],y+58,14.5,G,214,295,bold=False,left=True)
  add(p+'引导','想找【外企】实习/项目的留学生  了解',685,24,width=438,accent=('【外企】',G))
 slide=None;plate('名单尾页',8.7)
 subs([0,2,2.767,5.267,6,6.8,8.7,10.033,11.267],'留学生外企实习项目专场|正式开启|寒暑假实习/日常实习都有|不限经验|可以远程|覆盖科技/金融/快消|互联网/医药等方向|留学生敲【外企】|我帮你匹配')
def three():
 begin(3);plate('湾区')
 add('标题','大湾区海归人才会压轴局',45,36,'ffcc42',width=414,start=.06,stroke='164166',fade=.15)
 add('副标题','线上线下同步捞人',94,27,'fff6df',start=.2,fade=.14)
 add('届别','26~29届真的不能错过了',132,22,'fff9df',start=.35,stroke='15304a',fade=.15)
 lines='''华为、腾讯、比亚迪、招行、南方科大、华师全挤在
大湾区抢人了！年前大湾区还剩下两场压轴人才会。
都是大厂云集，教育、科技、金融、快消全方面覆
盖，就等26~29届的留学生了。
● 广东省线上人才会：12月31日结束。线上举办，
教育部和广东省共同主办，超三千家企业和超一万个
岗位，包含本土头部企业+出海国际名企，不管是
想归国求职还是看海外岗都有机会。
● 香港国际职业博览会：2027年1月21日~24日。
线下举办，香港投资推广署支持，旨在促进海外和内
地公司在香港的发展。适合想在香港就业，同时关注
海内外国际岗位的留学生。
想在年前拿offer，安心过年的留学生千万别错过
了。26~27届看全职，28~29届盯实习。家长可以先
收藏好，帮孩子线上看看企业，再去线下精准投递。'''
 for k,(line,y,t) in enumerate(zip(lines.splitlines(),[178,205,231,257,292,319,345,372,408,434,460,486,522,548,575],[.55,1,1.42,1.88,2.18,2.65,3.11,3.55,3.9,4.35,4.78,5.21,5.5,5.96,6.41])):
  hit={2:'教育、科技、金融、快消',3:'26~29届',4:'● 广东省线上人才会：12月31日',8:line,13:'26~27届看全职，28~29届盯实习'}.get(k)
  add('正文%02d'%(k+1),line,y,19.5,'0a2536',46,449,t,bold=False,left=True,fade=.32,accent=(hit,'005d61') if hit else None)
 add('引导','留【粤】发您入口和简历模板。',646,22,W,start=7.14,fade=.55)
def four():
 global S,E
 begin(4);plate('加州封面',0,2);E=2
 add('封面标题','加州国际人才双选会',77,54,width=499,start=.035,fade=.15)
 add('地点','正式落地洛杉矶',170,51,Y,width=356,start=.18,stroke=K,fade=.18)
 add('日期','1月5日 即將启幕',252,41,W,width=300,start=.35,stroke=K,fade=.18)
 S=2;E=D;plate('加州内页',2)
 for k,t in enumerate(['选择对象：','参加方式：','参会企业：']):add('标签',t,43+90*k,24,W,270,128,2.11+.07*k,fade=.14)
 add('对象','美国境内26-29届国际学生',88,22,Y,start=2.14,stroke=K,under=True,fade=.17)
 add('方式','线下（加州）+线上（需提前5日申请）',178,21,W,start=2.21,under=True,fade=.17)
 for j,t in enumerate(['线下：','线上：']):add('类型',t,269+180*j,21,'005585',270,64,2.26+.12*j,fade=.14)
 for k,line in enumerate(['苹果，Alphabet，Meta，英伟达，特斯拉，思科，','甲骨文，英特尔，惠普，X，OpenAI，博通，Visa，','富国银行，SoFi，Block','微软，IBM，万事达卡，摩根大通，高盛，花旗，美','国银行，伯克希尔哈撒韦，AT&T，戴尔，惠普企业','，ZoomInfo，Palantir，贝莱德']):
  add('企业名单%02d'%(k+1),line,[314,359,404,494,539,584][k],21,W,start=2.27+.035*k,fade=.23,stroke='300000')
 add('引导','敲【求职】进入报名申请通道',658,30,width=414,start=2.08,fade=.18,accent=('【求职】','d9200c'))
def five():
 global S,E
 begin(5);E=31/30;plate('江浙沪封面',0,E)
 add('封面主标题','秋招变冬招',239,56,K,stroke=W)
 add('封面副标题','江浙沪大厂集体补录',342,40,W,stroke=K)
 add('封面重点','扎堆去上海杭州才会捞留学生',439,37,'27f12e',stroke=K)
 S=E;E=D;plate('江浙沪内页',S)
 add('内页标题','秋招变冬招 江浙沪大厂集体补录',65,33,width=480)
 add('内页副标题','扎堆去上海杭州才会捞留学生',110,30,'375938',under=True)
 lines='''今年江浙沪的补录是彻底急了，年末大厂扎堆来人才会捞留学
生。而且这三场都是企业付费，求职者免费参加的。付出成本
就是想真心招人的，孩子去了能一口气把长三角的好企业全见
个遍，效率比网上海投高出一万倍
第一场：12月19日，上海青年人才就业专场。
覆盖智能制造、商务服务、数字科技、医药健康、外贸商贸等
多个行业，都是赚钱的风口行业！想在上海发展拿高薪的留学
生可以重点关注。
第二场：12月21日—23日，杭州大型冬季线上人才会。
提供800个线上展位，网易、蚂蚁集团、阿里巴巴、西门子、
星巴克等企业参与，覆盖互联网、科技、医疗、制造、工程等
行业，线上举办，人在海外也能直接投递！
第三场：12月26日，上海重点就业对接专场。
由区人力资源和社会保障局主办，线上线下同步进行，重点对
接应届生就业需求，想在上海发展的26~27届同学可以重点关
注。
这三场人才会都有线上通道，孩子回没回国都能投，家长也能
帮忙看看，想让孩子抓住这波补录机会，拿到offer安心跨年的
千万别错过了。留【长】我发您入口合集。'''
 for k,line in enumerate(lines.splitlines()):add('正文%02d'%(k+1),line,169.5+27.68*k,17.5,R if k in [4,8,12] else K,33,474,1.06,left=True,fade=.43,accent=('【长】',R) if k==18 else None)

def save(test=False):
 obj=copy.deepcopy(sc)
 if test:
  slot=obj['slots'][0];s='短标题' if I%2 else '本地试填标题换行测试'
  slot['source_text']=s;slot['runs'][0]['range']=[0,len(s)]
  obj['styles'][slot['runs'][0]['style_id']]['size_jy']=min(obj['styles'][slot['runs'][0]['style_id']]['size_jy'],(slot['safe_width_px']/9.6)/len(s))
  line=next(x for x in obj['slots'] if len(x['source_text'])>=10 and len(x['runs'])==1 and x!=slot)
  s='试填文案测试自动换行与长段落边界'
  line['source_text']=s;line['runs'][0]['range']=[0,len(s)]
  obj['styles'][line['runs'][0]['style_id']]['size_jy']=min(obj['styles'][line['runs'][0]['style_id']]['size_jy'],(line['safe_width_px']/9.6)/len(s))
 root=b/('试填' if test else '精修')/('VF25_1224_%02d_'%I+names[I]+('_试填' if test else '_v01'))
 if root.exists():raise FileExistsError(root)
 res=draft.build_original(obj,root)
 doc=read(root/'draft_content.json')
 if I==2:
  for j in range(3):
   seg=next(t for t in doc['tracks'] if t['name']=='品牌'+str(j))['segments'][0]
   txt=next(t for t in doc['tracks'] if ('0%d_标题'%(j+1)) in t['name'])['segments'][0]
   keys=copy.deepcopy(txt['common_keyframes'])
   for prop in keys:
    prop['id']=str(uuid.uuid4()).upper()
    for k,(_,value) in zip(prop['keyframe_list'],movements(j)):
     k['id']=str(uuid.uuid4()).upper();k['values']=[value]
   seg['common_keyframes']=keys
  write(root/'draft_content.json',doc)
 write(root/'scene.json',obj)
 meta=read(root/'draft_meta_info.json')
 meta['draft_id']=str(uuid.uuid4()).upper()
 meta['draft_name']=root.name
 meta['tm_duration']=doc['duration']
 write(root/'draft_meta_info.json',meta)
 write(root/'manifest.json',draft.project_manifest(root))
 assert not draft.missing_assets(doc,root)
 assert sorted(json.loads(x['content'])['text'] for x in doc['materials']['texts'])==sorted(x['source_text'] for x in obj['slots'])
 print(root.name,len(obj['slots']),len(res['gaps']),res['gaps'][:1],meta['draft_id'])
if __name__=='__main__':
 for n in sys.argv[1:]:
  [one,two,three,four,five][int(n)-1]()
  save();save(True)

