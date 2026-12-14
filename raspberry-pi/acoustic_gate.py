"""Conservative acoustic background classifier. No transcription or actuation."""
import json
import hashlib
import logging
from pathlib import Path
import time

FEATURE_VERSION = 1


def extract_features(pcm):
    import numpy as np
    if not pcm or len(pcm) % 2 or len(pcm) < 16000:
        raise ValueError('Need at least 0.5s mono PCM16 at 16kHz')
    x = np.frombuffer(pcm, dtype='<i2').astype(np.float64) / 32768.
    x -= np.mean(x)
    x /= max(float(np.sqrt(np.mean(x*x))), 1e-6)
    starts = np.arange(0, len(x)-400+1, 160)
    frames = x[starts[:, None]+np.arange(400)]
    energy = np.mean(frames*frames, axis=1)
    spec = np.abs(np.fft.rfft(frames*np.hanning(400), n=512))**2 + 1e-12
    hz = np.linspace(0, 8000, 257)
    mel = lambda f: 2595*np.log10(1+f/700)
    bounds = 700*(10**(np.linspace(mel(80), mel(7600), 34)/2595)-1)
    filters = np.maximum(0, np.minimum((hz[None,:]-bounds[:-2,None])/(bounds[1:-1,None]-bounds[:-2,None]),
                                       (bounds[2:,None]-hz[None,:])/(bounds[2:,None]-bounds[1:-1,None])))
    logmel = np.log(spec@filters.T+1e-9)
    logmel -= logmel.mean(axis=1, keepdims=True)
    dct = np.cos(np.pi/32*(np.arange(32)+.5)[None,:]*np.arange(1,14)[:,None])
    mfcc = logmel@dct.T
    delta = np.diff(mfcc, axis=0)
    vals, names = [], []
    def put(label, value):
        a = np.asarray(value).reshape(-1)
        vals.extend(a.tolist()); names.extend(f'{label}_{i}' for i in range(len(a)))
    for label, matrix in [('mel',logmel),('mfcc',mfcc)]:
        put(label+'_mean',matrix.mean(axis=0)); put(label+'_std',matrix.std(axis=0))
    put('mel_iqr',np.percentile(logmel,75,axis=0)-np.percentile(logmel,25,axis=0))
    put('mfcc_delta_std',delta.std(axis=0))
    norm = spec/spec.sum(axis=1,keepdims=True)
    centroid = (norm*hz).sum(axis=1)/8000
    bandwidth = np.sqrt((norm*(hz-centroid[:,None]*8000)**2).sum(axis=1))/8000
    flatness = np.exp(np.log(spec).mean(axis=1))/spec.mean(axis=1)
    flux = np.sqrt(np.mean(np.diff(norm,axis=0)**2,axis=1))
    zcr = np.mean(frames[:,1:]*frames[:,:-1]<0,axis=1)
    logenergy = np.log(energy+1e-8)
    logenergy -= np.mean(logenergy)
    for label, v in [('centroid',centroid),('bandwidth',bandwidth),('flatness',flatness),
                     ('flux',flux),('zcr',zcr),('logenergy',logenergy)]:
        put(label,[np.mean(v),np.std(v),np.percentile(v,10),np.percentile(v,90)])
    for lag in [1,5,10,20]:
        den = np.dot(logenergy,logenergy)
        put('energy_autocorr_'+str(lag),[np.dot(logenergy[:-lag],logenergy[lag:])/den if den>1e-10 else 0.])
    values = np.asarray(vals,dtype=np.float64)
    if not np.isfinite(values).all(): raise ValueError('Nonfinite acoustic features')
    return values, names


def forest_probability(model, values):
    result = 0.
    for tree in model['trees']:
        node = 0
        while tree['left'][node] >= 0:
            f = tree['feature'][node]
            node = tree['left'][node] if values[f] <= tree['threshold'][node] else tree['right'][node]
        result += tree['noise_probability'][node]
    return result / len(model['trees'])


def score_features(model, values):
    import numpy as np
    if len(values) != len(model['feature_names']): raise ValueError('Feature shape mismatch')
    scaled = (values-np.asarray(model['center']))/np.asarray(model['scale'])
    refs = np.asarray(model['noise_references'])
    distance = float(np.sqrt(np.mean((refs-scaled)**2,axis=1)).min())
    probability = forest_probability(model,values)
    return probability, distance


class AcousticGate:
    def __init__(self, path=None):
        self.model = None
        self.session = None
        self.path = Path(path) if path else Path(__file__).with_name('acoustic_gate_model.json')
        try:
            data = json.loads(self.path.read_text())
            if data.get('schema') not in (FEATURE_VERSION,2):
                raise ValueError('Unsupported acoustic model')
            if data['schema']==1 and not data.get('trees'):
                raise ValueError('Missing acoustic trees')
            if data['schema']==2:
                model_path = self.path.with_name('acoustic_gate.onnx')
                if hashlib.sha256(model_path.read_bytes()).hexdigest()!=data['onnx_sha256']:
                    raise ValueError('Acoustic ONNX hash mismatch')
            self.model = data
            logging.info('[ACOUSTIC MODEL] Loaded %s',data.get('created_at'))
        except Exception:
            logging.warning('[ACOUSTIC MODEL] Unavailable; keep normal recognition')

    def decide(self, pcm):
        start = time.monotonic()
        result = dict(reject=False,status='unavailable')
        if self.model is None: return result
        try:
            if self.model['schema']==2:
                import numpy as np
                from audio_frontend import logmel_input
                if self.session is None:
                    import onnxruntime as ort
                    opts=ort.SessionOptions();opts.intra_op_num_threads=1;opts.inter_op_num_threads=1
                    self.session=ort.InferenceSession(str(self.path.with_name('acoustic_gate.onnx')),
                        sess_options=opts,providers=['CPUExecutionProvider'])
                logits=self.session.run(None,{'logmel':logmel_input(pcm)[None]})[0][0]
                scores=np.exp(logits-logits.max());probability=float(scores[0]/scores.sum());distance=None
                if not np.isfinite(probability):raise ValueError('Invalid acoustic probability')
            else:
                values,_ = extract_features(pcm)
                probability,distance = score_features(self.model,values)
            policy = self.model['policy']
            reject = bool(policy['enabled'] and probability>=policy['noise_threshold']
                          and (distance is None or distance<=policy['max_noise_distance']))
            result.update(reject=reject,status='background' if reject else 'pass_uncertain_or_speech',
                          noise_probability=round(probability,5),noise_distance=None if distance is None else round(distance,5))
        except Exception:
            result['status']='error_keep_audio'
            logging.exception('[ACOUSTIC MODEL] Inference failed; keep normal recognition')
        result['inference_sec']=round(time.monotonic()-start,4)
        return result
