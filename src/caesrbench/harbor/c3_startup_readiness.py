"""Original registered C3 startup deadlines outside the service process.

The original startup_controller.WAIT_SCRIPT semantics are retained: failed
journal first; passed journal plus ready; then running-stage expiry, polling at
0.1s. The caller retains its original setup deadline and no retry is introduced.
The existing no-follow reader and PID/start checks also apply to this route.
"""
from .c3_readiness import _PRELUDE

STARTUP_READ = _PRELUDE + r'''
import math
expected=json.loads(sys.argv[5])
if identity is None:raise ValueError('Startup needs an exact live service identity')
def evidence():
 result={}
 names=[identity['label']+'.log']
 names+=['renderer-startup/'+str(i)+suffix for i in range(4) for suffix in ('.json','.log')]
 for name in names:
  try:result[name]=regular(p.parent/name,65536 if name.endswith('.log') else 4096,True)
  except FileNotFoundError:continue
  except Exception as exc:result[name]={'refused':type(exc).__name__}
 return result
def emit(status,report,**extra):
 print(json.dumps(dict(status=status,report=report,identity=identity,evidence=evidence(),**extra)))
def failure(category,error,stage=None,**extra):
 return dict(status='failed',category=category,error=error,stage=stage,**extra)
def journal():
 value=regular(p.parent/'startup.json',limit)
 raw=base64.b64decode(value['data'],validate=True)
 report=json.loads(raw)
 if (type(report) is not dict or report.get('schema_version')!='c3-startup-v1'
     or report.get('config')!=expected or report.get('status') not in ('running','passed','failed')):
  raise ValueError('Original startup journal identity/status differs')
 if report['status']=='running':
  stage=report.get('stage');started=report.get('stage_started');bound=report.get('stage_limit_s')
  if (stage not in ('environment','scene','first_render','subsequent_render','initial_observation','transport')
      or type(started) not in (int,float) or not math.isfinite(started) or started>time.monotonic()
      or type(bound) not in (int,float) or not math.isfinite(bound) or bound<=0
      or bound!=expected.get(stage)):
   raise ValueError('Original startup journal stage/clock differs')
 return report
while True:
 reason=lifetime()
 if reason:
  # The original server commonly writes its failed journal immediately before
  # exiting. Keep that category/stage; a passed journal never revives a dead PID.
  try:report=journal()
  except Exception:report=None
  emit('startup_failed' if report is not None and report['status']=='failed' else 'service_exited',
       report,reason=reason);break
 try:report=journal()
 except FileNotFoundError:report=None
 except Exception as exc:
  emit('startup_failed',failure('implementation','Malformed startup journal',
       evidence_error_type=type(exc).__name__));break
 if report is not None:
  if report['status']=='failed':
   emit('startup_failed',report);break
  if report['status']=='passed':
   try:ready=regular(p,limit)
   except FileNotFoundError:pass
   except Exception as exc:
    emit('startup_failed',failure('implementation','Invalid startup ready marker',
         evidence_error_type=type(exc).__name__));break
   else:
    if lifetime():continue
    if time.monotonic()>=end:
     emit('startup_failed',failure('startup_timeout','Service startup deadline exceeded'));break
    emit('startup_passed',report,value=ready);break
  if report['status']=='running' and time.monotonic()-report['stage_started']>report['stage_limit_s']:
   stage=report['stage']
   emit('startup_failed',failure('renderer_timeout' if stage in ('first_render','subsequent_render','initial_observation')
       else 'startup_timeout','Stage deadline exceeded',stage,
       elapsed_s=time.monotonic()-report['stage_started'],limit_s=report['stage_limit_s']),journal=report);break
 if time.monotonic()>=end:
  emit('startup_failed',failure('startup_timeout','Service startup deadline exceeded'),journal=report);break
 time.sleep(min(.1,max(0,end-time.monotonic())))
'''
