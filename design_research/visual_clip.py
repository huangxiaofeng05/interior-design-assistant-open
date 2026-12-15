"""Local, paired Chinese CLIP encoder. Only explicit setup may download weights."""
from functools import lru_cache
from pathlib import Path
import sys
import threading

from . import semantic

ROOT=semantic.DATA/'semantic-models'/'chinese-clip'
MODEL='Chinese-CLIP ViT-B/16'
REPO='Xenova/chinese-clip-vit-base-patch16'
REV='f26904860903e70e050b8f48255e5f48401816e9'
FILES={
    'onnx/model.onnx':'d4e282affd5f09e196856cc63fbd0e77c576f598fdf6f6bb78ee61f1ef7cd770',
    'tokenizer.json':'7dfbf1966ebf99d471c3796e9b457329d2b2182b817e144f1e904b957745c839'
}
DIM=512
VERSION=REV+'-rgb224-v1'
_LOCK=threading.RLock()


@lru_cache(maxsize=1)
def _load(root,stat):
    for name,expected in FILES.items():
        semantic.verify(root/Path(name).name,expected)
    runtime=semantic.RUNTIME
    if runtime.is_dir() and str(runtime) not in sys.path:
        sys.path.insert(0,str(runtime))
    import onnxruntime as ort
    from tokenizers import Tokenizer
    tokenizer=Tokenizer.from_file(str(root/'tokenizer.json'))
    tokenizer.enable_truncation(max_length=52)
    tokenizer.enable_padding(pad_id=0,pad_token='[PAD]')
    options=ort.SessionOptions()
    options.intra_op_num_threads=4
    options.inter_op_num_threads=1
    options.add_session_config_entry('session.intra_op.allow_spinning','0')
    run=ort.InferenceSession(str(root/'model.onnx'),sess_options=options,providers=['CPUExecutionProvider'])
    return tokenizer,run


def _pixels(image):
    import numpy as np
    from PIL import Image
    rgb=image.convert('RGB').resize((224,224),Image.Resampling.BICUBIC)
    data=np.asarray(rgb,dtype=np.float32)/255.
    mean=np.asarray([.48145466,.4578275,.40821073],np.float32)
    std=np.asarray([.26862954,.26130258,.27577711],np.float32)
    return ((data-mean)/std).transpose(2,0,1)


def embed(texts=(),images=()):
    """The exported graph requires both input branches even for one-sided search."""
    import numpy as np
    with _LOCK:
        stats=[(ROOT/Path(n).name).stat() for n in FILES]
        tok,run=_load(ROOT,tuple((s.st_size,s.st_mtime_ns) for s in stats))
        outputs=[[],[]]
        for start in range(0,max(len(texts),len(images)),6):
            t=texts[start:start+6]
            imgs=images[start:start+6]
            batch=tok.encode_batch(list(t) or [''])
            data=dict(input_ids=np.asarray([x.ids for x in batch],np.int64),
                      attention_mask=np.asarray([x.attention_mask for x in batch],np.int64),
                      pixel_values=np.stack([_pixels(x) for x in imgs]) if imgs else np.zeros((1,3,224,224),np.float32))
            labels=[('text_embeds',len(t)),('image_embeds',len(imgs))]
            result=iter(run.run([name for name,n in labels if n],data))
            for i,(name,n) in enumerate(labels):
                if not n:
                    continue
                vectors=next(result)
                norm=np.linalg.norm(vectors,axis=1,keepdims=True)
                if vectors.shape!=(n,DIM) or not np.all(np.isfinite(norm)&(norm>0)):
                    raise ValueError('图文特征无效')
                outputs[i].append(vectors/norm)
    return tuple(np.concatenate(v).astype('<f4') if v else np.empty((0,DIM),np.float32) for v in outputs)
