"""Optional local BGE reranker. No network, query logging or disk caching.

BAAI/bge-reranker-base (MIT), ONNX conversion from Xenova/bge-reranker-base.
https://huggingface.co/BAAI/bge-reranker-base
https://huggingface.co/Xenova/bge-reranker-base
"""
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from threading import Lock

ROOT = Path(__file__).resolve().parent.parent / 'research-data' / 'semantic-models' / 'rerank'
REVISION = '280bcc27a84e0b898c251e06fddb25171bd9b101'
FILES = {
    'onnx/model_quantized.onnx': 'dd98f3e67837d23210a6b7550c08cced4f61845b940ac45be3565840a10f3244',
    'tokenizer.json': '48564c5c7d3fa64d85d95e65414a542385f88b0f128fd8d4163fd7a57f2be05c',
}
_LOCK = Lock()


@lru_cache(maxsize=1)
def _load(stamp):
    import onnxruntime as ort
    from tokenizers import Tokenizer

    for name, expected in FILES.items():
        hasher = sha256()
        with (ROOT / Path(name).name).open('rb') as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b''):
                hasher.update(block)
        if hasher.hexdigest() != expected:
            raise RuntimeError('重排模型文件校验失败')
    tokenizer = Tokenizer.from_file(str(ROOT / 'tokenizer.json'))
    tokenizer.enable_truncation(max_length=256)
    tokenizer.enable_padding(pad_id=tokenizer.token_to_id('<pad>'), pad_token='<pad>')
    options = ort.SessionOptions()
    options.intra_op_num_threads = 4
    options.inter_op_num_threads = 1
    options.add_session_config_entry('session.intra_op.allow_spinning', '0')
    session = ort.InferenceSession(str(ROOT / 'model_quantized.onnx'), sess_options=options,
                                   providers=['CPUExecutionProvider'])
    return tokenizer, session


def score(query, documents):
    """Sigmoid relevance scores in input order. They are not calibrated probabilities."""
    if not documents:
        return []
    try:
        import numpy as np
        result = []
        with _LOCK:
            stats = [(ROOT / Path(name).name).stat() for name in FILES]
            tokenizer, session = _load(tuple((s.st_size, s.st_mtime_ns) for s in stats))
            for start in range(0, len(documents), 8):
                pairs = [(query[:2048], text[:2048]) for text in documents[start:start + 8]]
                batch = tokenizer.encode_batch(pairs)
                data = dict(input_ids=np.asarray([e.ids for e in batch], dtype=np.int64),
                            attention_mask=np.asarray([e.attention_mask for e in batch], dtype=np.int64))
                logits = session.run(None, data)[0].reshape(-1)
                if len(logits) != len(pairs) or not np.isfinite(logits).all():
                    raise ValueError('重排模型输出异常')
                result.extend((1 / (1 + np.exp(-np.clip(logits, -60, 60)))).tolist())
        return result
    except Exception as exc:
        raise RuntimeError('本地交叉重排不可用') from exc
