"""Explicit offline verification or download of the public ONNX files. Never runs on lookup."""
import argparse
from pathlib import Path
import shutil
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

from . import semantic, cross_rank


def install(repo, revision, dest, files, download=False):
    for name, expected in files.items():
        target = dest / Path(name).name
        if target.is_file():
            semantic.verify(target, expected)
        elif not download:
            raise FileNotFoundError(target)
        else:
            dest.mkdir(parents=True, exist_ok=True)
            url = f'https://huggingface.co/{repo}/resolve/{revision}/{name}'
            with NamedTemporaryFile(dir=dest, delete=False) as output:
                tmp = Path(output.name)
            try:
                with urlopen(url, timeout=90) as response, tmp.open('wb') as out:
                    shutil.copyfileobj(response,out,length=1024*1024)
                semantic.verify(tmp, expected)
                tmp.replace(target)
            finally:
                tmp.unlink(missing_ok=True)
        print('已校验',target.name,expected)


def main():
    parser=argparse.ArgumentParser(description='校验本地语义模型')
    parser.add_argument('--download',action='store_true',help='下载缺失的公开模型文件')
    parser.add_argument('--visual',action='store_true',help='一并校验或下载本地图文模型')
    args=parser.parse_args()
    install(semantic.REPO,semantic.REV,semantic.MODEL_DIR,semantic.FILES,args.download)
    install('Xenova/bge-reranker-base',cross_rank.REVISION,cross_rank.ROOT,cross_rank.FILES,args.download)
    if args.visual:
        from . import visual_clip
        install(visual_clip.REPO,visual_clip.REV,visual_clip.ROOT,visual_clip.FILES,args.download)


if __name__=='__main__':
    main()
