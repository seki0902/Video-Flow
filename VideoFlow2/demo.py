from core import HOME
from editor import parse
from layout import render
for f in (HOME/'samples').glob('*.json'):
    d=parse(f.read_text(encoding='utf8'))
    print(render(d,HOME/'示例输出'/f.stem,HOME/'samples'))
