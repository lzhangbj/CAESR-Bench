"""Frozen nonperiodic environmental input; never target-trajectory telemetry."""
import hashlib,json
from pathlib import Path
import numpy as np

class WindRecord:
    def __init__(self, record=None):
        self.record = record if record is not None else json.loads(Path(__file__).with_name('wind_record.json').read_text())
        self.times=np.asarray(self.record['times'],float)
        self.values=np.asarray(self.record['vectors'],float)
        self.centers=np.asarray(self.record['centers'],float)
        self.widths=np.asarray(self.record['widths'],float)
        if (self.times.ndim!=1 or len(self.times)<2 or not np.isfinite(self.times).all() or
            self.times[0]!=0 or not np.all(np.diff(self.times)>0) or
            self.values.shape!=(len(self.times),3,3) or not np.isfinite(self.values).all() or
            self.centers.shape!=(2,3) or self.widths.shape!=(2,3) or
            not np.isfinite(self.centers).all() or not np.isfinite(self.widths).all() or (self.widths<=0).any()):
            raise ValueError('Invalid wind record')
        self.digest=hashlib.sha256(json.dumps(self.record,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    def coefficients(self,t):
        if not np.isfinite(t) or t<0 or t>self.times[-1]+1e-08:raise ValueError('Time outside frozen wind record')
        i=min(max(int(np.searchsorted(self.times,t,side='right'))-1,0),len(self.times)-2)
        u=np.clip((t-self.times[i])/(self.times[i+1]-self.times[i]),0.0,1.0)
        u=u*u*(3-2*u)
        return (1-u)*self.values[i]+u*self.values[i+1]
    def sample(self,points,t):
        c=self.coefficients(t)
        return self.at_coefficients(points,c)
    def at_coefficients(self,points,c):
        offset=(np.asarray(points)[...,None,:]-self.centers)/self.widths
        weights=np.exp(-0.5*np.sum(offset*offset,axis=-1))
        return c[0]+weights@c[1:]
