"""Shared deterministic 16kHz PCM -> normalized log-Mel for the acoustic CNN."""
import numpy as np


def logmel_input(pcm):
    if not pcm or len(pcm)%2 or len(pcm)<16000:
        raise ValueError('Need >=0.5s PCM16 mono at 16kHz')
    x=np.frombuffer(pcm,dtype='<i2').astype(np.float32)/32768.
    x-=x.mean()
    starts=np.arange(0,len(x)-400+1,160)
    frames=x[starts[:,None]+np.arange(400)]
    spec=np.abs(np.fft.rfft(frames*np.hanning(400),n=512))**2
    hz=np.linspace(0,8000,257)
    mel=lambda f:2595*np.log10(1+f/700)
    bounds=700*(10**(np.linspace(mel(80),mel(7600),34)/2595)-1)
    filters=np.maximum(0,np.minimum((hz[None,:]-bounds[:-2,None])/(bounds[1:-1,None]-bounds[:-2,None]),
                                    (bounds[2:,None]-hz[None,:])/(bounds[2:,None]-bounds[1:-1,None])))
    features=np.log(spec@filters.T+1e-9)
    features=(features-features.mean())/max(float(features.std()),1e-5)
    times=np.linspace(0,len(features)-1,128)
    image=np.stack([np.interp(times,np.arange(len(features)),features[:,k]) for k in range(32)])
    image=np.clip(image,-6,6).astype(np.float32)
    if not np.isfinite(image).all():raise ValueError('Nonfinite logmel')
    return image[None,:,:]
