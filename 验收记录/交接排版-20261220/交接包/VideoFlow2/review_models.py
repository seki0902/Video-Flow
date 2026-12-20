"""Small local classifiers. No third party calls or automatic downloads."""
from functools import lru_cache
import re
from core import digest
from install_review import MODELS,ARTIFACTS

@lru_cache(maxsize=2)
def load(name):
    import onnxruntime as ort
    from tokenizers import Tokenizer
    meta=next(x[-1] for x in ARTIFACTS if x[0]==name)
    paths=[MODELS/(name+x) for x in ('.json','.onnx')]
    if not all(p.is_file() and p.stat().st_size==size and digest(p)==sha
               for p,(size,sha) in zip(paths,meta)):
        raise FileNotFoundError('模型文件不完整')
    options=ort.SessionOptions()
    options.intra_op_num_threads=3
    options.inter_op_num_threads=1
    options.add_session_config_entry('session.intra_op.allow_spinning','0')
    session=ort.InferenceSession(str(paths[1]),options,providers=['CPUExecutionProvider'])
    tok=Tokenizer.from_file(str(paths[0]))
    tok.enable_truncation(max_length=192)
    return tok,session

def infer(name,text,pair=None):
    import numpy as np
    tok,session=load(name)
    enc=tok.encode(text,pair)
    parts={'input_ids':enc.ids,'attention_mask':enc.attention_mask,'token_type_ids':enc.type_ids}
    logits=session.run(None,{v.name:np.array([parts[v.name]],np.int64) for v in session.get_inputs()})[0][0]
    exp=np.exp(logits-logits.max(-1,keepdims=True))
    return tok,enc,exp/exp.sum(-1,keepdims=True)

def spell(text):
    for start in range(0,len(text),145):
        sub=text[start:start+145]
        if len(re.findall('[一-鿿]',sub))<4:continue
        tok,enc,probs=infer('spell',sub)
        for (i,j),p in zip(enc.offsets,probs):
            if j!=i+1 or p.max()<.965:continue
            old=sub[i:j]
            new=tok.id_to_token(int(p.argmax()))
            if old!=new and re.fullmatch('[一-鿿]',old) and re.fullmatch('[一-鿿]',new):
                yield sub[max(0,i-5):j+5],old,new

def contradiction(source,claim):
    _,_,probs=infer('nli',source[:105],claim[:80])
    return float(probs[2])
