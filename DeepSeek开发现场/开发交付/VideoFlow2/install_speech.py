"""Optional local multilingual speech recognizer for media review."""
from install_review import MODELS,fetch
from core import digest
from functools import lru_cache
import os
import sys
ROOT=MODELS/'whisper-base'
SOURCE='https://huggingface.co/Systran/faster-whisper-base/resolve/ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66/'
FILES={
    'config.json':(2309,'56a6d8110d311f19c8f0471e562832c7527f146b567275bfca59fcf7c184da9a'),
    'tokenizer.json':(2203239,'fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab'),
    'vocabulary.txt':(459861,'34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913'),
    'model.bin':(145217532,'d01c3014881c9c6f3133c182f3d2887eb6ca1c789a7538c5c007196857a0a6a9')
}

@lru_cache(maxsize=1)
def model():
    from faster_whisper import WhisperModel
    for name,(size,sha) in FILES.items():
        path=ROOT/name
        if path.stat().st_size!=size or digest(path)!=sha:
            raise ValueError('语音模型文件校验失败。')
    return WhisperModel(str(ROOT),device='cpu',cpu_threads=min(os.cpu_count() or 2,4),
                        compute_type='int8',local_files_only=True)

def repair_downloads():
    """Retry partial downloads on 64-bit Windows Python 3.11, with pinned wheel digests."""
    from tempfile import TemporaryDirectory
    from urllib.request import urlopen
    from pathlib import Path
    import json,subprocess,platform
    if sys.version_info[:2]!=(3,11) or os.name!='nt' or platform.machine().lower()!='amd64':
        raise RuntimeError('仅为 Windows x64 Python 3.11 提供分段安装。')
    specs=[
        ('av','18.1.1','cp311-abi3-win_amd64.whl','2f93f859e0705abe2958889ef08699db44a3ff11964e1bbe2a6beb95a680e248'),
        ('ctranslate2','4.9.3','cp311-cp311-win_amd64.whl','cec393cff08f33a8cd2b382921f818e8caa2a7e9b8ba7a3d1a56e7dd75ec95da'),
        ('faster-whisper','1.2.1','py3-none-any.whl','79a66ad50688c0b794dd501dc340a736992a6342f7f95e5811be60b5224a26a7')]
    with TemporaryDirectory() as tmp:
        paths=[]
        for package,version,tag,sha in specs:
            name=package.replace('-','_')+'-'+version+'-'+tag
            with urlopen(f'https://pypi.org/pypi/{package}/{version}/json',timeout=20) as f:
                meta=next(x for x in json.load(f)['urls'] if x['filename']==name)
            if not meta['url'].startswith('https://files.pythonhosted.org/') or meta['digests']['sha256']!=sha:
                raise ValueError('软件包元数据校验失败。')
            path=Path(tmp)/name
            fetch(meta['url'],path,meta['size'],sha)
            paths.append(str(path))
        subprocess.run([sys.executable,'-m','pip','install','--disable-pip-version-check',*paths],check=True)

if __name__=='__main__':
    if '--repair' in sys.argv:repair_downloads()
    ROOT.mkdir(parents=True,exist_ok=True)
    for name,(size,sha) in FILES.items():fetch(SOURCE+name,ROOT/name,size,sha)
    print('语音模型校验完成。')
