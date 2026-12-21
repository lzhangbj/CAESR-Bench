"""Maintainer-side scoring of a complete independent material rollout."""
import sys, json, zipfile, zlib
from pathlib import Path
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"src"))
from caesrbench.tasks.d6_common.errors import InfrastructureError, InvalidPrediction, reference_npz, real_array
from metrics import metrics

def score_prediction(prediction, truth, metric_version=None):
    from caesrbench.tasks.d6_common.metrics import check_version
    check_version(metric_version,'D6.2')
    prediction, truth = (Path(prediction), Path(truth))
    t=reference_npz(truth)
    try:
        real_array(t['frames'],shape=(225,2673,3),name='reference frames')
        real_array(t['xy'],shape=(2673,2),name='reference coordinates')
        real_array(t['times_s'],shape=(225,),name='reference time')
        if not np.all(np.diff(t['times_s'])>0):raise ValueError('Reference clock')
        reference_check=metrics(t['frames'],t['frames'],t['xy'],metric_version)
        if not reference_check['usable']:raise ValueError('Reference metric support')
    except Exception as exc:raise InfrastructureError('Invalid material reference') from exc
    try:
        report = json.loads((prediction / 'report.json').read_text())
        if report.get('status') != 'completed' or report.get('completed_steps') != 224 or len(report.get('steps', [])) != 224:
            raise ValueError('Incomplete trajectory')
        residual=real_array([x['max_force_residual_N'] for x in report['steps']],shape=(224,),name='residual')
        if not np.all((residual>=0)&(residual<=2e-05)):raise ValueError('Invalid equilibrium residual')
        with np.load(prediction/'prediction.npz',allow_pickle=False) as data:
            frames=real_array(data['frames'],shape=t['frames'].shape,name='prediction')
            if not np.array_equal(data['xy'],t['xy']) or not np.array_equal(data['times_s'],t['times_s']):raise ValueError('Coordinate/time grid mismatch')
            row=metrics(frames,t['frames'],t['xy'],metric_version)
        row['seconds']=report.get('seconds')
        return row
    except (ValueError,KeyError,OSError,IndexError,TypeError,EOFError,zipfile.BadZipFile,zlib.error) as exc:
        raise InvalidPrediction(str(exc)) from exc
