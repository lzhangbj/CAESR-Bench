# Third-party notices

CAESR-Bench (code and published materials) contains or redistributes the
third-party works listed below. Each remains under its own licence; the licence
texts are kept next to the files where the upstream project ships one. The
project's own code is released under the MIT License (see `LICENSE`).


## Robot models (MuJoCo Menagerie and other robot descriptions)

| Model | Used in | Licence | Notes |
|---|---|---|---|
| Franka Emika Panda (MuJoCo Menagerie) | D7.1; component reused in D11.1 | Apache License 2.0 | licence file shipped with the model |
| Wonik Robotics Allegro Hand (MuJoCo Menagerie) | D7.1, D9.1 | BSD 2-Clause, Copyright (c) 2016, SimLab | licence file shipped with the model; the upstream README states BSD-2-Clause |
| Unitree G1 (MuJoCo Menagerie) | D7.2, D7.5, D8.2, D9.2 | BSD 3-Clause, Copyright (c) 2016-2023 HangZhou YuShu TECHNOLOGY CO.,LTD. ("Unitree Robotics") | licence file shipped; D7.5 uses a compact head mesh derived from Menagerie G1 `head_link.STL` (revision f3b6013629c7b94f8ee93fd977b161fa8350f9bc), made with Blender 4.5.3 LTS |
| Unitree Go2 (MuJoCo Menagerie) | D5.4 | BSD 3-Clause, Unitree Robotics |  |
| unitree_rl_gym deployment code (observation ordering and scales) | D9.2 | BSD 3-Clause, Unitree Robotics | licence file shipped |
| Universal Robots UR10e (MuJoCo Menagerie) | D10.1 | BSD 3-Clause, Copyright 2018 ROS Industrial Consortium | licence file shipped |
| Robotiq 2F-85 gripper (MuJoCo Menagerie) | D10.1 | BSD, Copyright (c) 2013, ROS-Industrial | licence file shipped |
| PAL Robotics TIAGo++ (MuJoCo Menagerie) | D8.5 | Apache License 2.0 | licence file shipped |
| OSRF Absolem tracked robot model | D9.5 | Apache License 2.0 (the package metadata declares BSD; both declarations are retained) | licence file shipped |
| Fetch robot meshes | D7.4 | Creative Commons Attribution-NonCommercial-ShareAlike 4.0 (CC BY-NC-SA 4.0), source revision d22b98f6c21577895f4d2e3a8bd54e329083732b, modified (planar base, task wrist camera, bounded equivalent traction, finger contact changes) |  |

## Scene assets

| Asset | Used in | Licence / attribution |
|---|---|---|
| "Sewing Machine from India" by ASHISH (Sketchfab, obtained through Objaverse 1.0) | D1.2 (private reference) | Creative Commons Attribution, as listed in the source metadata |
| "Horse" by Henry S / henrysteve973 (Sketchfab) | D3.5 (private reference) | CC BY 4.0, as stated in the acquired archive's `license.txt` |
| Poly Haven textures, HDRIs and models (including the Pine Forest collection, `industrial_sunset_02`, `industrial_workshop_foundry`) | D1.5, D7.3, D8.3, D9.2, D9.4, D9.5 | CC0 1.0 Universal |
| ambientCG material Wood049 | D8.5 | CC0 1.0 Universal |
| Blender bundled studio lights, matcaps and assets | all tasks that ship Blender | as stated in Blender's own licence files |

## Simulation and rendering software

| Software | Used in | Licence |
|---|---|---|
| Blender 4.5.3 LTS | C1 tasks, C3 simulators, C4 tasks | GNU General Public License (GPL); the full licence texts ship with the Blender runtime under `blender/license/` |
| MuJoCo | C2, C3, C4 tasks | Apache License 2.0 |
| NVIDIA Newton physics code | D6.1 and other C2/C4 tasks | Apache License 2.0 (`SPDX-License-Identifier: Apache-2.0` in the source) |
| JSBSim with the c172p (Cessna 172P) aircraft model | D8.3 | LGPL-2.1 |
| DiffCloth | D3.4 (reference preparation) | MIT |

## Fonts

| Font | Used in | Licence |
|---|---|---|
| DejaVu fonts (`fonts-dejavu-core`) | `caesr-base` image; D7.4 rendering | Bitstream Vera / DejaVu font licence; the copyright file ships as `DejaVu-COPYRIGHT` or `/usr/share/doc/fonts-dejavu-core/copyright` |

## Python runtimes and packages

- **CPython** interpreters shipped inside the task runtimes: Python Software
  Foundation License.
- **Python wheels** shipped in task runtimes and in `shared/runtime-assets/`
  (for example NumPy, SciPy, Pillow): each under its own licence, as stated in
  the wheel's metadata. `shared/shared-index.json` lists each wheel with its
  upstream download URL and SHA-256.
- The controller's dependencies (Harbor, LiteLLM, PyYAML and their dependencies)
  are installed from the Python Package Index and are not redistributed.

## Container images

`caesr-base` and `caesr-proxy` are built from Ubuntu 22.04 packages (each under
its own licence, see `/usr/share/doc/*/copyright` in the image). The images are
not redistributed by this project; users build them.

## Datasets with their own terms

D1.3 (ScanNet++), D1.4 (Hi4D, SMPL-X), D2.3 (ARCTIC, MANO), D2.4 (Harmony4D,
SMPL) and D2.5 (Waymo Open Dataset) are built from data and models with their
own terms of use. Their materials are not in the public dataset; they are
provided on request, see
[docs/MATERIALS.md](docs/MATERIALS.md#restricted-tasks).
