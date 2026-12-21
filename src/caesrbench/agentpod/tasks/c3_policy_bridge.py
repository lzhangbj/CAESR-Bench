"""D9 policy bridge for the agent-in-Pod evaluation; runs in the policy Pod.

A derived version of ``tasks/c3_common/policy_bridge.py`` with the file mailbox replaced by
one TCP connection. Untrusted, like the original: every deadline, reply check and score
is enforced by the trusted driver (``c3_policy_driver.py``) in the simulator Pod.

    python3 -I c3_policy_bridge.py [--port 7450] [--manifest /submission/submission.json]

1. Binds ``0.0.0.0:<port>`` *before* the policy starts (the policy cannot take the port
   first), then launches the manifest ``command`` exactly as the original bridge does (own
   session, JSON lines on stdin/stdout, non-blocking pipes, reply cap 16 KiB, stderr kept
   with a bound).
2. Accepts exactly one connection (the driver; the listener is closed afterwards) and sends
   ``{'kind': 'ready'}`` (the original ``policy-ready`` file).
3. Frames: 4-byte big-endian length + ``c3_transport.encode`` payload.
   ``{'kind':'request','token':t,'payload':{...}}`` -> ``{'token':t,'response':'<line>\\n'}``
   or ``{'token':t,'fault':{kind,message,stderr,exit_code}}`` (the original envelopes);
   ``{'kind':'close'}`` or a closed connection -> kill the policy's process group, exit.
   Camera arrays become ``.npy`` files under ``--observation-dir`` with ``{path,dtype,shape}``
   descriptors (the original ``materialize``).

Standard library plus ``/public/c3_transport.py`` (which needs numpy for camera arrays,
as the original bridge did); no ``caesrbench`` import.
"""
import argparse
import json
import os
from pathlib import Path
import select
import signal
import socket
import struct
import subprocess
import sys
import time
import uuid

REPLY_BYTES = 16384
STDERR_TAIL = 8192


def materialize(observation, directory):
    import numpy as np
    directory.mkdir(parents=True, exist_ok=True)
    result = {}
    for key, value in observation.items():
        if key == 'cameras':
            result[key] = {}
            for camera, data in value.items():
                result[key][camera] = {}
                for field, array in data.items():
                    if isinstance(array, np.ndarray):
                        path = directory / (camera + '_' + field + '.npy')
                        temporary = directory / ('.sensor-' + uuid.uuid4().hex + '.npy')
                        np.save(temporary, array, allow_pickle=False)
                        temporary.chmod(0o444)
                        temporary.replace(path)
                        result[key][camera][field] = {'path': str(path), 'dtype': str(array.dtype),
                                                      'shape': list(array.shape)}
                    else:
                        result[key][camera][field] = array
        elif isinstance(value, np.ndarray):
            result[key] = value.tolist()
        else:
            result[key] = value
    return result


class Closed(Exception):
    """The driver closed the connection or asked to close."""


def read_exact(conn, count):
    buf = bytearray()
    while len(buf) < count:
        block = conn.recv(count - len(buf))
        if not block:
            raise Closed('driver connection closed')
        buf.extend(block)
    return bytes(buf)


def send_frame(conn, value, encode):
    payload = encode(value)
    conn.sendall(struct.pack('!I', len(payload)) + payload)


def main(argv=None):
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--command', help='JSON list (default: the manifest command)')
    group.add_argument('--manifest', default='/submission/submission.json')
    parser.add_argument('--bind', default='0.0.0.0')
    parser.add_argument('--port', type=int, default=7450)
    parser.add_argument('--public', default='/public', help='directory holding c3_transport.py')
    parser.add_argument('--observation-dir', default='/work/policy_observation')
    parser.add_argument('--accept-timeout', type=float, default=1500.0)
    parser.add_argument('--stderr-limit', type=int, default=1 << 20,
                        help='bytes of policy stderr forwarded to this process\'s stderr')
    args = parser.parse_args(argv)
    sys.path.insert(0, args.public)
    from c3_transport import encode, decode, MAX_FRAME

    command = json.loads(args.command) if args.command else json.loads(Path(args.manifest).read_text())['command']
    if not isinstance(command, list) or not command or not all(isinstance(c, str) for c in command):
        raise SystemExit('policy command must be a non-empty list of strings')
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind((args.bind, args.port))
    listener.listen(1)
    obs_dir = Path(args.observation_dir)
    child = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             start_new_session=True, bufsize=0)
    for stream in (child.stdin, child.stdout, child.stderr):
        os.set_blocking(stream.fileno(), False)
    stderr_tail = bytearray()
    forwarded = 0
    conn = None
    closed = [False]

    def drain_stderr():
        nonlocal forwarded
        # Bound work per poll so a noisy child cannot starve close/deadline checks.
        for _ in range(16):
            try:
                data = os.read(child.stderr.fileno(), 4096)
            except BlockingIOError:
                break
            if not data:
                break
            stderr_tail.extend(data)
            del stderr_tail[:-STDERR_TAIL]
            if forwarded < args.stderr_limit:
                part = data[:args.stderr_limit - forwarded]
                forwarded += len(part)
                sys.stderr.buffer.write(part)
                sys.stderr.buffer.flush()

    def closing():
        """The original ``policy-close`` check: any data or EOF from the driver while a request
        is pending means close (the driver never sends a second request before a reply)."""
        drain_stderr()
        if closed[0]:
            return True
        readable, _, _ = select.select([conn], [], [], 0)
        if readable:
            closed[0] = True
        return closed[0]

    def write_request(wire):
        view = memoryview(wire)
        while view:
            if closing():
                return False
            try:
                count = os.write(child.stdin.fileno(), view)
            except BlockingIOError:
                time.sleep(.001)
                continue
            if count <= 0:
                raise BrokenPipeError('Policy stdin closed')
            view = view[count:]
        return True

    def next_packet():
        """Wait for the next driver frame while draining the policy's stderr."""
        while True:
            drain_stderr()
            readable, _, _ = select.select([conn], [], [], 0.05)
            if readable:
                break
        conn.settimeout(30)
        try:
            (length,) = struct.unpack('!I', read_exact(conn, 4))
            if not 0 < length <= MAX_FRAME:
                raise Closed('driver frame bound')
            try:
                packet = decode(read_exact(conn, length))
            except ValueError as exc:
                raise Closed(f'undecodable driver frame: {exc}') from None
        finally:
            conn.settimeout(None)
        if not isinstance(packet, dict) or packet.get('kind') != 'request':
            raise Closed('close requested')
        return packet

    packet = None
    try:
        listener.settimeout(args.accept_timeout)
        try:
            conn, _ = listener.accept()
        finally:
            listener.close()
        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        send_frame(conn, {'kind': 'ready'}, encode)
        pending = b''
        while True:
            packet = next_packet()
            payload = packet['payload']
            if 'observation' in payload:
                payload['observation'] = materialize(payload['observation'], obs_dir)
            if not write_request((json.dumps(payload, allow_nan=False) + '\n').encode()):
                return
            while b'\n' not in pending:
                if closing():
                    return
                try:
                    block = os.read(child.stdout.fileno(), REPLY_BYTES + 1 - len(pending))
                except BlockingIOError:
                    time.sleep(.001)
                    continue
                if not block:
                    raise EOFError('Policy stdout closed')
                pending += block
                if len(pending) > REPLY_BYTES:
                    raise ValueError('Policy stdout bound')
            line, pending = pending.split(b'\n', 1)
            # Drain already-written extra stdout and reject it as a protocol fault.
            if pending:
                raise ValueError('Unsolicited extra policy stdout')
            try:
                extra = os.read(child.stdout.fileno(), REPLY_BYTES)
            except BlockingIOError:
                extra = b''
            if extra:
                raise ValueError('Unsolicited extra policy stdout')
            send_frame(conn, {'token': packet['token'], 'response': (line + b'\n').decode()}, encode)
    except (Closed, socket.timeout, ConnectionError):
        return
    except (EOFError, ValueError, BrokenPipeError) as exc:
        # Diagnostic evidence only; the trusted driver enforces deadlines and scoring.
        code = child.poll()
        if isinstance(exc, (EOFError, BrokenPipeError)):
            try:
                code = child.wait(timeout=.1)
            except subprocess.TimeoutExpired:
                pass
            drain_stderr()
        fault = {'kind': 'policy_crash' if isinstance(exc, (EOFError, BrokenPipeError)) else 'policy_protocol_error',
                 'message': str(exc)[:1000], 'exit_code': code,
                 'stderr': bytes(stderr_tail).decode('utf-8', errors='replace')}
        if packet is not None and conn is not None:
            try:
                send_frame(conn, {'token': packet['token'], 'fault': fault}, encode)
            except OSError:
                pass
    finally:
        try:
            os.killpg(child.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        child.wait()
        drain_stderr()
        if conn is not None:
            conn.close()


if __name__ == '__main__':
    main()
