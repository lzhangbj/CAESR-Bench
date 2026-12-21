"""Guest-local HTTP proxy bridge; outer proxy makes every destination decision."""
import os
import select
import socket
import socketserver
import subprocess
import sys
import threading


class Bridge(socketserver.BaseRequestHandler):
    def handle(self):
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as remote:
            remote.connect('/run/caesrbench-egress.sock')
            while True:
                ready,_,_=select.select([self.request,remote],[],[],60)
                if not ready:return
                for source in ready:
                    data=source.recv(65536)
                    if not data:return
                    (remote if source is self.request else self.request).sendall(data)


class Server(socketserver.ThreadingMixIn,socketserver.TCPServer):
    daemon_threads=True
    allow_reuse_address=True


def main():
    with Server(('127.0.0.1',18080),Bridge) as proxy:
        threading.Thread(target=proxy.serve_forever,daemon=True).start()
        try:return subprocess.call(sys.argv[1:])
        finally:proxy.shutdown()


if __name__=='__main__':sys.exit(main())
