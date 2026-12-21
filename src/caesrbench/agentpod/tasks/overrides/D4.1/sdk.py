"""Optional protocol + generic solver adapter; no target model construction."""
from pathlib import Path
import json,sys
import numpy as np
from generic_solver import ImplicitDriver

def serve(make_model):
    for line in sys.stdin:
        try:
            msg=json.loads(line);method=msg['method'];p=msg['payload']
            if method=='init':
                public=Path(p['public_root']);case=Path(p['case_root'])
                with np.load(public/'boundary.npz',allow_pickle=False) as z:boundary=dict(z)
                initial=p['initial_state'];rest=np.asarray(initial['positions'],dtype=float);free=np.asarray(initial['free_indices'],dtype=int)
                numerical=json.loads((public/'numerical_support.json').read_text())  # the generic solver's own default settings
                control=json.loads((case/'control.json').read_text());model=make_model(boundary)
                driver=ImplicitDriver(model,numerical);driver.reset(model.rest,np.zeros_like(model.rest));step=0;out={'time_s':0.}
            elif method=='advance':
                n=round(float(p['dt_s'])/driver.dt)
                if n<0 or abs(n*driver.dt-float(p['dt_s']))>1e-6:raise ValueError('Invalid interval')
                for _ in range(n):step+=1;driver.step(model.load(control,step*driver.dt))
                out={'time_s':step*driver.dt}
            elif method=='export_state':
                x,v=model.export(driver.x,driver.v);out={'time_s':step*driver.dt,'displacements':(np.asarray(x)[free]-rest[free]).tolist(),'velocities':np.asarray(v)[free].tolist()}
            else:raise ValueError('Unknown method')
            response={'request_id':msg['request_id'],'status':'ok','output':out}
        except Exception as exc:response={'request_id':msg.get('request_id'),'status':'error','error':str(exc)}
        print(json.dumps(response,allow_nan=False),flush=True)
