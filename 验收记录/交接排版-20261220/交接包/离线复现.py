"""在新目录复现两版招聘预览。只读随包样例，不连接飞书或剪映。"""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "VideoFlow2"))

import editor
import layout
import replica
from core import read


def main():
    source = HERE / "交接样例"
    bank = source / "试排版式"
    key = "75ae4876582bd2c8b04d"
    output = Path(tempfile.mkdtemp(prefix="本地复现-", dir=HERE))
    print("新建输出目录", output, flush=True)
    for tag in ("招聘远程", "招聘北京"):
        folder = source / tag
        dest = output / tag
        assets = dest / "素材"
        assets.mkdir(parents=True)
        replica.install(bank, key, assets)
        copy = editor.parse((folder / "文案.json").read_text(encoding="utf-8-sig"))
        shutil.copyfile(folder / "配音.wav", assets / "配音.wav")
        movie = layout.render(copy, dest, assets)
        actual, expected = read(dest / "完成.json"), read(folder / "完成.json")
        for field in ("size", "fps", "frames", "pages", "audio"):
            if actual[field] != expected[field]:
                raise ValueError(f"{tag} 的 {field} 与样例不一致")
        subprocess.run([layout.ff(), "-nostdin", "-v", "error", "-xerror", "-i", str(movie),
                        "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-"], check=True)
        print(tag, "音视频解码及分页检查通过", movie, flush=True)


if __name__ == "__main__":
    main()
