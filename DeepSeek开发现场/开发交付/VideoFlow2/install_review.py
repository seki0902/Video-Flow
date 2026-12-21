"""Optional CPU-only language models. No executable remote code, all downloads pinned."""
from concurrent.futures import ThreadPoolExecutor
import hashlib, os, time, tempfile
from urllib.request import Request, urlopen
from core import PROFILE, digest

MODELS=PROFILE/'review-models'
ARTIFACTS=[
 ('spell','Xenova/macbert4csc-base-chinese','7ebfe81cf502576e93c844b95354840b2ecb5c28',
  ((439124,'7dfbf1966ebf99d471c3796e9b457329d2b2182b817e144f1e904b957745c839'),
   (103596411,'0c40a55ed4cae6df2fb32c666fb21c75bcea3543cd2dac653e0b4aff22e1e8c7'))),
 ('nli','onnx-community/multilingual-MiniLMv2-L6-mnli-xnli-ONNX','ca5daf3d11b6c4b3143b1f4602a2edfb64c3ad7e',
  ((17082832,'d0091a328b3441d754e481db5a390d7f3b8dabc6016869fd13ba350d23ddc4cd'),
   (107415176,'55614f3c7da74184742eaa0006b978744437aa91de9ba4913db42f94d7844a8f')))]
def fetch(url,target,size,sha):
    if target.is_file() and digest(target)==sha: return
    part=target.with_name(target.name+'.partial')
    block=1400000
    cache=target.with_name(target.name+'.chunks')
    cache.mkdir(exist_ok=True)
    def piece(i):
        end=min(size,i+block)-1
        path=cache/str(i)
        if path.is_file() and path.stat().st_size==end-i+1:return path
        for wait in (0,1,2,4):
            try:
                time.sleep(wait)
                req=Request(url,headers={'Range':f'bytes={i}-{end}','Accept-Encoding':'identity'})
                with urlopen(req,timeout=35) as f:
                    if f.status!=206 or f.headers.get('Content-Range')!=f'bytes {i}-{end}/{size}':
                        raise IOError('range')
                    data=f.read(block+1)
                if len(data)!=end-i+1:raise IOError('short read')
                path.write_bytes(data)
                return path
            except OSError:pass
        raise IOError(f'{target.name} 第 {i//block+1} 段下载失败。再次运行可续传。')
    with ThreadPoolExecutor(5) as pool:
        paths=list(pool.map(piece,range(0,size,block)))
    with part.open('wb') as f:
        for path in paths:f.write(path.read_bytes())
    if digest(part)!=sha:
        part.unlink()
        for path in paths:path.unlink()
        raise ValueError(target.name+' 校验失败，未加载')
    os.replace(part,target)
    for path in paths:path.unlink()
    cache.rmdir()
    print('已验证',target.name,flush=True)
def install(model):
    tag,repo,rev,pair=model
    for name,ext,(size,sha) in zip(('tokenizer.json','onnx/model_quantized.onnx'),('.json','.onnx'),pair):
        fetch('https://huggingface.co/'+repo+'/resolve/'+rev+'/'+name,MODELS/(tag+ext),size,sha)
if __name__=='__main__':
    MODELS.mkdir(exist_ok=True,parents=True)
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(install,ARTIFACTS))
