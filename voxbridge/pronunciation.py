"""Local phoneme recognition and reference alignment, not an accent-rating model."""
import argparse
from dataclasses import dataclass, asdict
import json
from pathlib import Path
import math
import sys
from .providers import decode_audio, ProviderError
from .manifest import verify_manifest


@dataclass(frozen=True)
class Phone:
    token: str
    start_ms: int
    end_ms: int
    confidence: float


def decode_ctc(logits, vocab, blank, duration_ms):
    import numpy as np
    matrix=np.asarray(logits,dtype=np.float32)
    if matrix.ndim!=2 or matrix.shape[0]<1 or matrix.shape[0]>3000 or matrix.shape[1]!=len(vocab) or not np.isfinite(matrix).all():
        raise ValueError("Invalid phoneme logits")
    ids=matrix.argmax(axis=1)
    shifted=matrix-matrix.max(axis=1,keepdims=True)
    probability=1.0/np.exp(shifted).sum(axis=1)
    frame_ms=duration_ms/len(ids)
    results=[]
    start=0
    for end in range(1,len(ids)+1):
        if end<len(ids) and ids[end]==ids[start]:continue
        idx=int(ids[start])
        token=vocab[idx]
        if idx!=blank and token not in ("<unk>","<s>","</s>","|"," "):
            results.append(Phone(token,round(start*frame_ms),round(end*frame_ms),round(float(probability[start:end].mean()),3)))
        start=end
    return results


def align(expected, actual):
    """Levenshtein alignment with times and edit categories for recognized phones."""
    if not expected or not actual or len(expected)>600 or len(actual)>600:
        raise ValueError("Both recordings need a bounded recognizable phone sequence")
    rows=len(expected)+1;cols=len(actual)+1
    costs=[[0]*cols for _ in range(rows)]
    for i in range(rows):costs[i][0]=i
    for j in range(cols):costs[0][j]=j
    for i in range(1,rows):
        for j in range(1,cols):
            costs[i][j]=min(costs[i-1][j]+1,costs[i][j-1]+1,
                            costs[i-1][j-1]+(expected[i-1].token!=actual[j-1].token))
    i,j=rows-1,cols-1;edits=[]
    while i or j:
        if i and j and costs[i][j]==costs[i-1][j-1]+(expected[i-1].token!=actual[j-1].token):
            a,b=expected[i-1],actual[j-1]
            kind="match" if a.token==b.token else "substitution"
            edits.append({"kind":kind,"expected":asdict(a),"actual":asdict(b)})
            i-=1;j-=1
        elif i and costs[i][j]==costs[i-1][j]+1:
            edits.append({"kind":"missing","expected":asdict(expected[i-1]),"actual":None});i-=1
        else:
            edits.append({"kind":"extra","expected":None,"actual":asdict(actual[j-1])});j-=1
    edits.reverse()
    errors=costs[-1][-1]
    return {"reference_phones":rows-1,"attempt_phones":cols-1,"edit_count":errors,
            "phone_error_rate":round(errors/(rows-1),3),"alignment":edits,
            "reference_mean_confidence":round(sum(x.confidence for x in expected)/len(expected),3),
            "attempt_mean_confidence":round(sum(x.confidence for x in actual)/len(actual),3),
            "interpretation":"Recognition-based differences; low confidence, dialect and recording quality may affect results. Not a validated pronunciation grade."}


class PhonemeModel:
    def __init__(self, directory):
        import onnxruntime as ort
        root=Path(directory).resolve()
        manifest=verify_manifest(root)
        for name in ("phonemes.onnx","vocab.json"):
            if name not in manifest["files"]:raise ValueError("Phoneme model manifest missing "+name)
        mapping=json.loads((root/"vocab.json").read_text(encoding="utf-8"))
        if not isinstance(mapping,dict) or not 2<=len(mapping)<=2000 or set(mapping.values())!=set(range(len(mapping))) or "<pad>" not in mapping:
            raise ValueError("Invalid CTC phoneme vocabulary")
        self.vocab={n:k for k,n in mapping.items()}
        self.blank=mapping["<pad>"]
        opts=ort.SessionOptions();opts.intra_op_num_threads=4;opts.inter_op_num_threads=1
        self.session=ort.InferenceSession(str(root/"phonemes.onnx"),sess_options=opts,providers=["CPUExecutionProvider"])
        inputs=self.session.get_inputs()
        if len(inputs)!=1 or inputs[0].name!="input_values" or inputs[0].type!="tensor(float)":
            raise ValueError("Unsupported phoneme model input signature")
        if len(self.session.get_outputs())!=1:raise ValueError("Unsupported phoneme model output signature")
        self.input=inputs[0].name
    def recognize(self, pcm):
        import numpy as np
        samples=np.frombuffer(pcm,dtype="<i2").astype(np.float32)/32768
        if not 4000<=len(samples)<=16000*15:
            raise ValueError("Phoneme recording must be 0.25–15 seconds")
        std=float(samples.std())
        if std<.002:raise ValueError("Recording is silent or too quiet")
        audio=(samples-float(samples.mean()))/math.sqrt(std*std+1e-7)
        logits=self.session.run(None,{self.input:audio[None,:]})[0]
        if logits.ndim!=3 or logits.shape[0]!=1:raise ValueError("Unsupported phoneme logits")
        return decode_ctc(logits[0],self.vocab,self.blank,len(samples)/16)


def read_audio(path):
    source=Path(path).expanduser().resolve()
    if not source.is_file() or source.stat().st_size>64*1024*1024:
        raise ValueError("Invalid audio path")
    return decode_audio(source.read_bytes())


def assess(directory, reference, attempt):
    model=PhonemeModel(directory)
    return align(model.recognize(read_audio(reference)),model.recognize(read_audio(attempt)))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model",required=True)
    parser.add_argument("--reference",required=True)
    parser.add_argument("--attempt",required=True)
    args=parser.parse_args()
    try:
        result=assess(args.model,args.reference,args.attempt)
        print(json.dumps(result,ensure_ascii=False))
        return 0
    except Exception as exc:
        # The CLI is local and can show actionable errors; never emit audio bytes.
        print("Pronunciation assessment:",str(exc) if isinstance(exc,(ValueError,ProviderError)) else type(exc).__name__,file=sys.stderr)
        return 1


if __name__=="__main__":sys.exit(main())
