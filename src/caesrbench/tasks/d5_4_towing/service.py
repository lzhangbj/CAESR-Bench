"""Host-only, quota-limited service; never mount in the learner root."""
import argparse,json,signal,socket,socketserver,time,resource
from pathlib import Path
from .kernel import ComponentKernel

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--model',required=True);p.add_argument('--socket',required=True)
    p.add_argument('--max-calls',type=int,default=500000);p.add_argument('--audit',type=Path)
    a=p.parse_args();kernel=ComponentKernel(a.model)
    audit=dict(requests=0,errors=0,calls={},seconds={},quota=a.max_calls)
    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            self.connection.settimeout(10)
            while True:
                try:
                    raw=self.rfile.readline(1024*1024+1)
                    if not raw:return
                    audit['requests']+=1
                    if len(raw)>1024*1024 or not raw.endswith(b'\n'):
                        audit['errors']+=1;return
                    reason='invalid support request'
                    try:
                        if audit['requests']>a.max_calls:raise ValueError('budget')
                        req=json.loads(raw,parse_constant=lambda s:(_ for _ in ()).throw(ValueError('nonfinite JSON')))
                        if not isinstance(req,dict):raise ValueError('request must be object')
                        op=req.get('op')
                        if op not in ('step','geometry','point_jacobian','smooth_dynamics'):
                            reason='unsupported operation';raise ValueError(reason)
                        start=time.monotonic();result=kernel.dispatch(req)
                        audit['calls'][op]=audit['calls'].get(op,0)+1
                        audit['seconds'][op]=audit['seconds'].get(op,0)+time.monotonic()-start
                        response=dict(ok=True,result=result)
                    except (ValueError,KeyError,TypeError,RuntimeError,OverflowError,RecursionError):
                        audit['errors']+=1
                        response=dict(ok=False,error='call budget exhausted' if audit['requests']>a.max_calls else reason)
                    self.wfile.write(json.dumps(response,allow_nan=False).encode()+b'\n');self.wfile.flush()
                    if audit['requests']>a.max_calls:return
                except (socket.timeout,ConnectionError):return
    def stop(*_):raise SystemExit(0)
    signal.signal(signal.SIGTERM,stop)
    try:
        with socketserver.UnixStreamServer(a.socket,Handler) as server:server.serve_forever()
    finally:
        usage=resource.getrusage(resource.RUSAGE_SELF)
        audit.update(max_rss_kib=usage.ru_maxrss,cpu_s=usage.ru_utime+usage.ru_stime)
        if a.audit:a.audit.write_text(json.dumps(audit,indent=2)+'\n')
        Path(a.socket).unlink(missing_ok=True)
if __name__=='__main__':main()
