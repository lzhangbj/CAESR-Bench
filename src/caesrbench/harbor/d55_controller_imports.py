"""Exact D5.5 installed worker roots; no ambient import-path inheritance."""
from pathlib import Path
from .artifact_backend import controller_code_identity,_plain
from .d52_native_metric import verify_controller_numerics
from .schema import ContractError,digest


def worker_environment(factory):
    from .d55_native_backend import D55Factory
    from .d55_development import D55DevelopmentFactory
    if type(factory) not in (D55Factory,D55DevelopmentFactory):
        raise ContractError('Exact native D5.5 controller factory required')
    if type(factory) is D55Factory and factory.recording_only:
        raise ContractError('Recording D5.5 factory cannot launch native workers')
    factory.verify()
    code=controller_code_identity();site=_plain(Path(code['root']).parent)
    expected=factory.controller_sha if type(factory) is D55Factory else factory.code_sha
    numerics=verify_controller_numerics(factory.runtime)
    if (digest(code)!=expected or _plain(Path(__file__).parent.parent)!=_plain(code['root'])
            or numerics.get('root')!=str(site)):
        raise ContractError('Verified D5.5 installed code and numerical roots differ')
    return dict(PYTHONPATH=str(site),PYTHONDONTWRITEBYTECODE='1',
        OPENBLAS_NUM_THREADS=str(factory.controls.controller_cpu),
        OMP_NUM_THREADS=str(factory.controls.controller_cpu),MKL_NUM_THREADS=str(factory.controls.controller_cpu))
