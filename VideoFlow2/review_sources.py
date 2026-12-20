"""Read explicit HTTPS sources or an opt-in public keyword search. No redirects or scripts."""
import http.client, socket, ssl, ipaddress, re, urllib.request
from urllib.parse import urlsplit,quote
from html.parser import HTMLParser

class Extractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.n=0
        self.parts=[]
    def handle_starttag(self,tag,attrs):
        if tag in ('script','style','noscript','svg','template'):self.n+=1
    def handle_endtag(self,tag):
        if tag in ('script','style','noscript','svg','template'):self.n=max(0,self.n-1)
    def handle_data(self,data):
        if not self.n and data.strip():self.parts.append(' '.join(data.split()))

def retrieve(url):
    u=urlsplit(url.strip())
    if u.scheme!='https' or not u.hostname or u.port not in (443,None) or u.username is not None or u.password is not None or len(url)>1600:
        raise ValueError('仅支持公开 HTTPS 网页。')
    host=u.hostname.encode('idna').decode()
    if not re.fullmatch(r'[a-zA-Z0-9.-]+',host):raise ValueError('域名不支持')
    ips=socket.getaddrinfo(host,443,type=socket.SOCK_STREAM)
    if not ips or any(not ipaddress.ip_address(x[4][0]).is_global or ipaddress.ip_address(x[4][0]).is_multicast for x in ips):
        raise ValueError('仅限公网地址。')
    # Honor the configured HTTPS proxy. Direct connections use the validated IP.
    ssl_ctx=ssl.create_default_context()
    proxy=urllib.request.getproxies().get('https')
    if proxy and not urllib.request.proxy_bypass(host):
        endpoint=urlsplit(proxy if '://' in proxy else 'http://'+proxy)
        if endpoint.scheme!='http' or endpoint.username or not endpoint.hostname:
            raise ValueError('当前代理不支持，请直接粘贴依据。')
        conn=http.client.HTTPSConnection(endpoint.hostname,endpoint.port or 80,timeout=10,context=ssl_ctx)
        conn.set_tunnel(host,443)
    else:
        conn=http.client.HTTPSConnection(host,timeout=9,context=ssl_ctx)
        for ip in sorted(ips,key=lambda item:item[0]!=socket.AF_INET)[:3]:
            try:
                raw=socket.create_connection((ip[4][0],443),timeout=4)
                conn.sock=ssl_ctx.wrap_socket(raw,server_hostname=host)
                break
            except OSError:continue
        if conn.sock is None:raise ConnectionError('公开网页连接失败')
    try:
        request_path=quote(u.path or '/',safe='/%!$&()*+,;=:@-._~')
        if u.query:request_path+='?'+quote(u.query,safe='=%&+/:,;@-._~')
        conn.request('GET',request_path,headers={'User-Agent':'VideoFlow/2.1','Accept':'text/html,text/plain'})
        response=conn.getresponse()
        if response.status!=200 or response.headers.get_content_type() not in ('text/html','text/plain'):
            raise ValueError('需提供可直接访问的正文地址。')
        body=response.read(2000001)
        if len(body)>2000000:raise ValueError('页面过大')
        charset=response.headers.get_content_charset() or 'utf-8'
        if charset.lower() not in ('utf-8','utf8','gb2312','gbk','gb18030','ascii'):raise ValueError('字符集不支持')
        parser=Extractor()
        parser.feed(body.decode(charset,'replace'))
        text='\n'.join(parser.parts).strip()
        if len(text)<60:raise ValueError('网页可读内容不足')
        return text[:5500]
    finally:
        conn.close()


def retrieve_many(text: str) -> tuple[str, list[dict]]:
    """Fetch up to six explicitly supplied HTTPS URLs, one per line."""
    urls = list(dict.fromkeys(line.strip() for line in text.splitlines() if line.strip()))
    checks = []
    evidence = []
    if len(urls) > 6:
        return '', [dict(name='公开网页', detail='最多填写六条链接。', status='未核验')]
    explicit=[]
    suggested=[]
    for value in urls:
        if value.startswith(('查：','查:')):
            if any(c['name']=='公开检索' for c in checks):
                checks.append(dict(name='公开检索',detail='每次只执行一条明确填写的搜索词。',status='未核验'))
                continue
            try:links=discover(value[2:].strip())
            except Exception:links=[]
            checks.append(dict(name='公开检索',detail=f'找到 {len(links)} 条符合域名和标题条件的候选来源。仅使用可读正文。',status='已检查' if links else '未核验'))
            suggested.extend(links)
        else:explicit.append(value)
    expanded=list(dict.fromkeys(explicit+suggested))
    if len(expanded)>6:
        checks.append(dict(name='检索范围',detail='优先读取手填链接，合计最多六页。其余候选未读取。',status='未核验'))
    for index, url in enumerate(expanded[:6], 1):
        try:
            page = retrieve(url)
            evidence.append(f'【公开网页 {index}】\n{page}')
            checks.append(dict(name=f'公开网页 {index}', detail=url+'　已读取正文，来源真实性仍需核实。', status='已检查'))
        except Exception as exc:
            checks.append(dict(name=f'公开网页 {index}', detail=url+f'　无法读取公开正文（{type(exc).__name__}），可手动粘贴依据。', status='未核验'))
    return '\n\n'.join(evidence), checks

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args):return None

def discover(keyword):
    """Send exactly the user-entered public search terms. Never include the job, OCR or paths."""
    import xml.etree.ElementTree as ET
    if not 3<=len(keyword)<=80 or re.search(r'[@/\\]|1[3-9]\d{9}',keyword):return []
    request=urllib.request.Request('https://cn.bing.com/search?format=rss&q='+quote(keyword,safe=''),
                                  headers={'User-Agent':'VideoFlow/2.1'})
    with urllib.request.build_opener(NoRedirect()).open(request,timeout=9) as stream:raw=stream.read(500001)
    if len(raw)>500000 or b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():return []
    def grams(s):
        s=re.sub(r'\W','',s.lower())
        return {s[i:i+2] for i in range(len(s)-1)}
    tokens=grams(keyword)
    links=[]
    for item in ET.fromstring(raw).findall('./channel/item'):
        link=item.findtext('link') or ''
        addr=urlsplit(link)
        if addr.path.lower().endswith(('.pdf','.zip','.xlsx','.doc','.docx')):continue
        if addr.scheme!='https' or not (addr.hostname or '').endswith(('.gov.cn','.edu.cn','.gov','.edu','.ac.uk','.gov.uk','.edu.hk','.gov.hk')):continue
        if len(grams(item.findtext('title') or '') & tokens)<max(2,len(tokens)*.6):continue
        if link not in links:links.append(link)
        if len(links)==3:break
    return links
