"""Maintainer-side client for rendering MuJoCo scenes through Blender 4.5.3 EEVEE.

The physics backend owns body poses; this bridge mirrors them into a persistent
Blender process and renders the declared cameras (C3 design, Section 3.6). The
Blender process is launched once per renderer and reused for every frame.

Depth semantics: Blender's Z pass is the distance along the camera view axis,
the same axial convention as MuJoCo's linearized depth. Background pixels carry
a large value (above the camera clip end) and are left to the caller to mask.
"""
import json
import os
import shutil
import socket
import struct
import subprocess
import tempfile
import time
from pathlib import Path

import numpy as np

SERVER = Path(__file__).with_name('blender_bridge_server.py')
GEOM_TYPES = {0: 'plane', 1: 'hfield', 2: 'sphere', 3: 'capsule', 4: 'ellipsoid', 5: 'cylinder', 6: 'box', 7: 'mesh'}


def _blender_binary(binary=None):
    from caesrbench.tasks.d1_common.oracle_scene import blender_executable
    return blender_executable(binary)


def _recv_exact(conn, n):
    buf = b''
    while len(buf) < n:
        chunk = conn.recv(n - len(buf))
        if not chunk:
            raise ConnectionError('Blender render server closed the socket')
        buf += chunk
    return buf


class CameraGroupRenderer:
    """Opt-in parallel camera groups on one allocated GPU, at most eight CPUs.

    Workers receive the same pose before rendering. A call returns only after
    every requested group finishes; errors propagate without partial frames.
    Each worker keeps all cameras because task styles may reference any mount.
    """

    def __init__(self, model, cameras, *, workers=2, **kwargs):
        from concurrent.futures import ThreadPoolExecutor
        if type(workers) is not int or not 1 <= workers <= min(4, len(cameras)):
            raise ValueError('Expected 1 to min(4, camera count) workers')
        self.cameras = dict(cameras)
        self.workers = []
        self.groups = [list(cameras)[i::workers] for i in range(workers)]
        self.pool = ThreadPoolExecutor(max_workers=workers)
        self.closed = False
        self.out_dir = Path(kwargs.pop('out_dir', None) or tempfile.mkdtemp(
            prefix='wb_camera_groups_', dir='/dev/shm' if os.path.isdir('/dev/shm') else None))
        threads = 8 // workers
        kwargs.update(process_threads=threads, render_threads=threads)
        kwargs['env'] = dict(os.environ if kwargs.get('env') is None else kwargs['env'],
                             OMP_NUM_THREADS=str(threads))
        try:
            for i in range(workers):
                self.workers.append(BlenderRenderer(model, cameras, out_dir=self.out_dir/str(i), **kwargs))
        except BaseException:
            self.close()
            raise
        self.process = self.workers[0].process
        self.hello = dict(self.workers[0].hello, camera_workers=workers, cpu_threads=workers*threads)
        self.last_render_s = None
        self.last_camera_spans = None
        self.last_startup_receipt = None

    def sync(self, data):
        if self.closed:
            raise RuntimeError('Camera renderer is closed')
        for worker in self.workers:
            worker.sync(data)

    def render(self, cameras=None):
        from concurrent.futures import wait
        import uuid
        if self.closed:
            raise RuntimeError('Camera renderer is closed')
        names = list(self.cameras if cameras is None else cameras)
        if len(set(names)) != len(names) or any(n not in self.cameras for n in names):
            raise ValueError('Unknown or duplicate camera')
        start = time.perf_counter()
        jobs = [(worker, self.pool.submit(worker.render, selected))
                for group,worker in zip(self.groups,self.workers)
                if (selected := [n for n in names if n in group])]
        if jobs:
            wait([future for _,future in jobs])
        frames = {}
        spans = {}
        receipts = []
        for worker,future in jobs:
            frames.update(future.result())
            spans.update(worker.last_camera_spans or {})
            receipts.append(worker.last_startup_receipt)
        self.last_render_s = time.perf_counter()-start
        self.last_camera_spans = spans
        self.last_startup_receipt = dict(request_id=uuid.uuid4().hex, pid=self.process.pid, workers=receipts)
        return {n: frames[n] for n in names}

    def export_scene(self, path):
        return self.workers[0].export_scene(path)

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.pool.shutdown(wait=True)
        errors = []
        try:
            for worker in self.workers:
                try:
                    worker.cleanup()
                except Exception as exc:
                    errors.append(exc)
        finally:
            shutil.rmtree(self.out_dir, ignore_errors=True)
        if errors:
            raise errors[0]

    cleanup = close


class BlenderRenderer:
    """Persistent EEVEE renderer mirroring a MuJoCo model.

    cameras: {camera_name: (width, height)} for MuJoCo cameras to render.
    geom_filter: callable(model, geom_id) -> bool selecting visual geoms (default: alpha > 0).
    style: optional path to a Python file defining style(bpy, scene, bodies, cams) run
           inside Blender after the generic build (materials, lights, world).
    """

    def __init__(self, model, cameras, *, blender=None, style=None, geom_filter=None,
                 eevee_samples=8, eevee_raytracing=False, out_dir=None, env=None, mesh_dir=None,
                 depth_mode='exr', rgb_format='PNG', render_threads=None, png_compression=15,
                 process_threads=None, shader_cache_dir=None):
        import mujoco
        if rgb_format not in ('PNG', 'TARGA_RAW'):
            raise ValueError('Unsupported RGB intermediate format')
        if render_threads is not None and (type(render_threads) is not int or not 1 <= render_threads <= 64):
            raise ValueError('render_threads must be an integer in [1,64]')
        if type(png_compression) is not int or not 0 <= png_compression <= 100:
            raise ValueError('png_compression must be an integer in [0,100]')
        if process_threads is not None and (type(process_threads) is not int or not 1 <= process_threads <= 64):
            raise ValueError('process_threads must be an integer in [1,64]')
        self.model = model
        self.cameras = dict(cameras)
        self._mujoco = mujoco
        self.out_dir = Path(out_dir or tempfile.mkdtemp(prefix='wb_blender_', dir='/dev/shm' if os.path.isdir('/dev/shm') else None))
        self.out_dir.mkdir(parents=True, exist_ok=True)
        description = self._describe(geom_filter, mesh_dir)
        description.update({'out_dir': str(self.out_dir), 'eevee_samples': eevee_samples,
                            'eevee_raytracing': eevee_raytracing, 'depth_mode': depth_mode,
                            'rgb_format': rgb_format, 'render_threads': render_threads,
                            'png_compression': png_compression})
        model_path = self.out_dir / 'model.json'
        model_path.write_text(json.dumps(description))
        self.sock_path = str(self.out_dir / 'bridge.sock')
        command = [_blender_binary(blender), '--background', '--factory-startup', '--disable-autoexec',
                   '--python-exit-code', '2', '--python', str(SERVER), '--', self.sock_path, str(model_path),
                   str(style) if style else '-']
        if process_threads is not None:
            command[1:1] = ['--threads', str(process_threads)]
        if shader_cache_dir is not None:
            cache = Path(shader_cache_dir)
            cache.mkdir(parents=True, exist_ok=True, mode=0o700)
            env = dict(os.environ if env is None else env)
            env.update(__GL_SHADER_DISK_CACHE='1', __GL_SHADER_DISK_CACHE_PATH=str(cache.resolve()))
        self.log = open(self.out_dir / 'blender.log', 'w')
        self.process = subprocess.Popen(command, stdout=self.log, stderr=subprocess.STDOUT, env=env)
        try:
            self.conn = self._connect(timeout=120.0)
            self.hello = self._recv()
            if not self.hello.get('ok'):
                raise RuntimeError('Blender bridge failed: %r' % self.hello)
        except BaseException:
            # A second camera failing to initialize must not orphan its process.
            self.close()
            raise
        self.last_render_s = None

    # -- model description ---------------------------------------------------
    def _describe(self, geom_filter, mesh_dir):
        m, mj = self.model, self._mujoco
        bodies = [{'name': mj.mj_id2name(m, mj.mjtObj.mjOBJ_BODY, i) or 'body_%d' % i} for i in range(m.nbody)]
        geoms = []
        for g in range(m.ngeom):
            rgba = [float(c) for c in m.geom_rgba[g]]
            keep = geom_filter(m, g) if geom_filter else rgba[3] > 0.0
            if not keep:
                continue
            gtype = GEOM_TYPES.get(int(m.geom_type[g]), 'unknown')
            name = mj.mj_id2name(m, mj.mjtObj.mjOBJ_GEOM, g) or 'geom_%d' % g
            entry = {'name': name, 'type': gtype, 'size': [float(s) for s in m.geom_size[g]],
                     'pos': [float(v) for v in m.geom_pos[g]], 'quat': [float(v) for v in m.geom_quat[g]],
                     'rgba': rgba, 'body': bodies[int(m.geom_bodyid[g])]['name']}
            if gtype == 'hfield':
                entry['type'] = 'mesh'
                entry['mesh_file'] = self._hfield_obj(int(m.geom_dataid[g]), name)
                entry['mesh_scale'] = [1.0, 1.0, 1.0]
            if gtype == 'mesh':
                mesh_id = int(m.geom_dataid[g])
                mesh_name = mj.mj_id2name(m, mj.mjtObj.mjOBJ_MESH, mesh_id)
                entry['mesh_name'] = mesh_name
                if mesh_dir:
                    for ext in ('.obj', '.stl'):
                        candidate = Path(mesh_dir) / (mesh_name + ext)
                        if candidate.is_file():
                            entry['mesh_file'] = str(candidate)
                            break
                entry['mesh_scale'] = [1.0, 1.0, 1.0]
            geoms.append(entry)
        cameras = []
        for name, (width, height) in self.cameras.items():
            cid = mj.mj_name2id(m, mj.mjtObj.mjOBJ_CAMERA, name)
            if cid < 0:
                raise KeyError('unknown MuJoCo camera %r' % name)
            cameras.append({'name': name, 'fovy': float(m.cam_fovy[cid]), 'width': int(width), 'height': int(height)})
        return {'bodies': bodies, 'geoms': geoms, 'cameras': cameras}

    def _hfield_obj(self, hid, name):
        """Write the heightfield's top surface as an OBJ in the geom's local frame (MuJoCo conventions)."""
        m = self.model
        nrow, ncol = int(m.hfield_nrow[hid]), int(m.hfield_ncol[hid])
        rx, ry, elev, _ = [float(v) for v in m.hfield_size[hid]]
        adr = int(m.hfield_adr[hid])
        data = np.asarray(m.hfield_data[adr:adr + nrow * ncol]).reshape(nrow, ncol)
        xs = np.linspace(-rx, rx, ncol)
        ys = np.linspace(-ry, ry, nrow)
        path = self.out_dir / ('hfield_%s.obj' % name)
        with open(path, 'w') as fh:
            for r in range(nrow):
                for c in range(ncol):
                    fh.write('v %.6f %.6f %.6f\n' % (xs[c], ys[r], data[r, c] * elev))
            for r in range(nrow - 1):
                for c in range(ncol - 1):
                    a = r * ncol + c + 1
                    b, cidx, d = a + 1, a + ncol + 1, a + ncol
                    fh.write('f %d %d %d\nf %d %d %d\n' % (a, b, cidx, a, cidx, d))
        return str(path)

    # -- transport -------------------------------------------------------------
    def _connect(self, timeout):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.process.poll() is not None:
                raise RuntimeError('Blender exited during startup; see ' + str(self.out_dir / 'blender.log'))
            if os.path.exists(self.sock_path):
                conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                try:
                    conn.connect(self.sock_path)
                    return conn
                except OSError:
                    conn.close()
            time.sleep(0.05)
        raise TimeoutError('Blender render server did not start')

    def _send(self, obj):
        payload = json.dumps(obj).encode('utf-8')
        self.conn.sendall(struct.pack('>I', len(payload)) + payload)

    def _recv(self):
        (n,) = struct.unpack('>I', _recv_exact(self.conn, 4))
        return json.loads(_recv_exact(self.conn, n).decode('utf-8'))

    def _call(self, obj):
        self._send(obj)
        reply = self._recv()
        if not reply.get('ok'):
            raise RuntimeError('Blender bridge error: %r' % reply)
        return reply

    # -- public API ------------------------------------------------------------
    def sync(self, data, *, visual_state=None):
        """Mirror body and camera frames from MjData (call after mj_forward/mj_step)."""
        m, mj = self.model, self._mujoco
        bodies = {}
        for b in range(m.nbody):
            name = mj.mj_id2name(m, mj.mjtObj.mjOBJ_BODY, b) or 'body_%d' % b
            bodies[name] = ([float(v) for v in data.xpos[b]], [float(v) for v in data.xquat[b]])
        cameras = {}
        for name in self.cameras:
            cid = mj.mj_name2id(m, mj.mjtObj.mjOBJ_CAMERA, name)
            quat = np.empty(4)
            mj.mju_mat2Quat(quat, data.cam_xmat[cid])
            cameras[name] = ([float(v) for v in data.cam_xpos[cid]], [float(v) for v in quat])
        message = {'cmd': 'poses', 'bodies': bodies, 'cameras': cameras}
        if visual_state is not None:
            message['visual_state'] = visual_state
        self._call(message)

    def render(self, cameras=None):
        """Return RGB and float32 depth; depth is None for explicit RGB-only mode."""
        from PIL import Image
        names = list(cameras or self.cameras)
        import uuid
        request_id = uuid.uuid4().hex
        reply = self._call({'cmd': 'render', 'cameras': names, 'request_id': request_id})
        self.last_startup_receipt = {'request_id': reply.get('request_id'), 'pid': reply.get('pid')}
        if reply.get('request_id') != request_id:
            raise RuntimeError('Renderer completion does not match request')
        self.last_render_s = reply['render_s']
        self.last_spans = reply.get('spans')
        self.last_camera_spans = reply.get('camera_spans')
        out = {}
        for name in names:
            paths = reply['cameras'][name]
            rgb = np.asarray(Image.open(paths['rgb']).convert('RGB'), dtype=np.uint8)
            depth = np.load(paths['depth']).astype(np.float32) if paths['depth'] is not None else None
            out[name] = (rgb, depth)
        return out

    def export_scene(self, path):
        """Maintainer-only editable scene export, including packed image assets."""
        return self._call({'cmd': 'save_scene', 'path': str(Path(path).resolve())})

    def close(self):
        try:
            self._send({'cmd': 'quit'})
            self._recv()
        except Exception:
            pass
        try:
            self.conn.close()
        except Exception:
            pass
        if self.process.poll() is None:
            try:
                self.process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                self.process.kill()
        self.log.close()

    def cleanup(self):
        self.close()
        shutil.rmtree(self.out_dir, ignore_errors=True)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
