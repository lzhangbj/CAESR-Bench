"""Local loopback adapter; trusted deployment uses the isolated file transport."""
import argparse
import base64
import io
import json
import signal
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import numpy as np
from PIL import Image

from .gateway import Gateway
from .world import World


def wire(value):
    if isinstance(value,bytes):return dict(encoding='png/base64',data=base64.b64encode(value).decode('ascii'))
    if isinstance(value,np.ndarray):
        if value.dtype==np.uint8 and value.ndim==3:
            # Lossless level 1 keeps identical pixels while avoiding needless
            # per-observation CPU time at the new common 960x720 resolution.
            buf=io.BytesIO();Image.fromarray(value).save(buf,format='PNG',compress_level=1)
            return dict(encoding='png/base64',data=base64.b64encode(buf.getvalue()).decode('ascii'))
        return value.tolist()
    if isinstance(value,np.generic):return value.item()
    if isinstance(value,dict):return {k:wire(v) for k,v in value.items()}
    if isinstance(value,(list,tuple)):return [wire(v) for v in value]
    return value


def serve(gateway,port=0):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_POST(self):
            try:
                count=int(self.headers.get('Content-Length','0'))
                if self.path!='/rpc' or not 0<count<=1_000_000:
                    self.send_error(400);return
                self.connection.settimeout(5)
                request=json.loads(self.rfile.read(count))
                reply=gateway.handle(request)
                encoded=json.dumps(wire(reply),allow_nan=False).encode()
            except (ValueError,TypeError):
                self.send_error(400);return
            self.send_response(200);self.send_header('Content-Type','application/json')
            self.send_header('Content-Length',str(len(encoded)));self.end_headers();self.wfile.write(encoded)
    # Single-threaded command execution preserves one paused world and ordering.
    return HTTPServer(('127.0.0.1',port),Handler)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--port',type=int,default=0);p.add_argument('--seconds',type=float,default=6000)
    p.add_argument('--physics-only',action='store_true',help='Diagnostic mode, never formal target evidence')
    args=p.parse_args()
    def interrupted(*_):raise KeyboardInterrupt
    signal.signal(signal.SIGTERM,interrupted)
    start=time.monotonic()
    with World(render=not args.physics_only) as world:
        server=serve(Gateway(world,seconds=max(0.001,args.seconds-(time.monotonic()-start))),args.port)
        print(json.dumps(dict(url=f'http://127.0.0.1:{server.server_port}/rpc',
                              observation_mode='local_no_render_diagnostic' if args.physics_only else 'rgb_only')),flush=True)
        try:server.serve_forever()
        except KeyboardInterrupt:pass
        finally:server.server_close()


if __name__=='__main__':main()
