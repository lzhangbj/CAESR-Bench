<h1 align="center">CAESR-Bench: Benchmarking Coding Agents for Executable Scene Replication</h1>

<p align="center">
  <a href="https://caesr-bench.github.io"><img src="https://img.shields.io/badge/Project_Page-caesr--bench.github.io-0f4c81" alt="Project Page"></a>
  <a href="https://arxiv.org/abs/2612.19738"><img src="https://img.shields.io/badge/arXiv-2612.19738-b31b1b?logo=arxiv&logoColor=white" alt="arXiv"></a>
  <img src="https://img.shields.io/badge/Code-Coming_Soon-orange" alt="Code Coming Soon">
  <img src="https://img.shields.io/badge/Dataset-Coming_Soon-orange" alt="Dataset Coming Soon">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-green" alt="License: MIT"></a>
</p>

<p align="center">
  <a href="https://caesr-bench.github.io/#video">
    <img src="assets/teaser.webp" alt="CAESR-Bench Overview" width="100%">
  </a>
  <br>
  <em>Click the image above to watch the overview video on the <a href="https://caesr-bench.github.io/#video">project page</a>.</em>
</p>

## Overview

**CAESR-Bench** measures how well coding agents build working, executable programs for embodied, simulation, and 3D tasks. It consists of **60 tasks** organized into **4 categories** and **12 task families** (5 tasks per family):

| Category | Question | Task Families |
|---|---|---|
| **C1 Reconstruction** | What is the scene? | D1 Static Scene Reconstruction · D2 Dynamic Scene Reconstruction · D3 Specification Implementation |
| **C2 Simulation** | How does it respond? | D4 Intrinsic Dynamics Modeling · D5 Interaction Modeling · D6 State Evolution Modeling |
| **C3 Control** | How can we reach a goal? | D7 Online Control · D8 Control Development · D9 Policy-based Control |
| **C4 Diagnosis** | What has changed? | D10 Passive Diagnosis · D11 Active Diagnosis · D12 Automated Parameter Calibration |

## Release Status

- [x] **Paper**: [arXiv:2612.19738](https://arxiv.org/abs/2612.19738)
- [x] **Project Page & Task Explorer**: [caesr-bench.github.io](https://caesr-bench.github.io)
- [ ] **Code & Evaluation Harness**: *Coming Soon*
- [ ] **Benchmark Dataset & Task Materials**: *Coming Soon*

We are finalizing the code, evaluation harness, and task materials for public release. Stay tuned!

## Citation

If you find CAESR-Bench useful in your research, please cite:

```bibtex
@article{zhang2026caesrbench,
  title   = {{CAESR-Bench}: Benchmarking Coding Agents for Executable Scene Replication},
  author  = {Zhang, Lin and Liu, Zhuoming and Yu, Zhuoran and Fan, Yue and Wang, Xinyi and Li, Bangzheng and Cai, Zefan and Ren, Yixuan and Tang, Zhenggang and Li, Yin},
  journal = {arXiv preprint arXiv:2612.19738},
  year    = {2026},
  url     = {https://arxiv.org/abs/2612.19738}
}
```

## License

This repository is released under the [MIT License](LICENSE).
