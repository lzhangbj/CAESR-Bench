# D5.5 GPU SDK

当前支持路线使用 fluid.py（Taichi Interaction）和 contact.cpp（C POD 接触插件），详见 [数值接口](GPU_PLUGIN_INTERFACE.md)。

## 编译与执行

公开包 sdk/ 包含基础流体支持、空响应示例、PBD-only 库和运行入口；include/ 提供 Eigen；deps/ 固定 Taichi 1.7.4 / NumPy 1.26.4。初态和公开控制在 inputs/。没有默认作者插件。

```bash
g++ -std=c++11 -O3 -DNDEBUG -march=native -fopenmp -DUSE_DOUBLE -fPIC -shared -I/public/sdk -I/public/include contact.cpp -o contact.so
PYTHONPATH=/public/deps:/public/sdk python /public/sdk/component_run.py --inputs /public/inputs --library /public/sdk/d55_pbd.so --fluid-plugin fluid.py --contact-plugin ./contact.so --case demo_surge --duration 10 --out result
```

运行入口保存连续推进的内部状态；评分适配器将网格原点位置转换为质心位置，并导出下列八字段。原始内部 NPZ 不能直接冒充评分输出。当前验收入口仅接收 GPU 插件；八字段评分表示不要求逐粒子对应。独立程序接入未纳入当前 runner。

## 开发工具

命令在普通终端中运行，所有时间都计入同一个截止时间。公开 demo 运行器为 `run_demo DEMO_ID [时长]`（即 /public/run_demo）：它用上面的 g++ 命令编译 /work/submission/contact.cpp（若有 /work/submission/sdk，先覆盖公开 sdk 副本），再以 /work/submission/fluid.py 在该公开 demo 上运行 component_run.py，结果写在 /work/runs/ 下。输出包含自身末帧俯视诊断 PNG 和整段 own_trajectory_summary.json（各时刻位姿、速度、水体范围；其中位置明确标注为网格原点），可直接查看而无需解析二进制 NPZ。支持 0.05–10 s（0.05 s 整数倍），默认完整 10 s；总开发时间为 3600 s，包含模型、编译、运行和工具；不设独立请求、token、费用、demo 次数或单次推理预算。不返回参考分数或未来真值。

提交可用 sdk/ 下的源码覆盖公开基础支持副本，包括修改墙／活塞代码。公开基础组件不是强制不可修改的隐藏引擎。开发预算是工具上限，不授权模型调用；实际 pilot 已按此配置完成；新一轮运行仍需显式安排。

## 案例和状态

manifest 声明稳定 object_id 顺序、几何/质量/完整惯量、流体物性、重力、半径、组件 dt/子步、控制、初态、输出时刻、资源限制和文件哈希。`inputs/initial_input.npz` 保留生成 t=0 的精确准备末态（包括密度、求解历史和原生位姿表示），避免四元数往返转换改变初始化；不含未来响应。初始线/角速度保留。表面评分点随几何公开。

NPZ 仅允许下列 float64 数组（allow_pickle=False）。水样本数 N 可变，B=3；不要求匹配参考粒子身份。

| 数组 | 形状 | 语义 |
| --- | --- | --- |
| time_s | scalar | 时间 |
| body_positions_m | [B,3] | 质心世界位置 |
| body_quaternions_xyzw | [B,4] | body→world 单位四元数 |
| body_linear_velocities_m_s | [B,3] | 世界线速度 |
| body_angular_velocities_rad_s | [B,3] | 世界角速度 |
| fluid_positions_m | [N,3] | 水体积分样本位置 |
| fluid_velocities_m_s | [N,3] | 局部速度 |
| fluid_volumes_m3 | [N] | 严格正的体积权重 |

读取前检查 ZIP 成员、展开字节数、NPY 头和形状；样本数、总水量、有限值、四元数、时钟和空间观测范围由评分器验证。详细阈值以 EVALUATION.md 为准。

Harbor publication: active development is 3600 seconds. The deadline is fixed; one reminder line appears about 10 minutes before it. Retries do not reset it. budget.json and contract.json/harbor_stages are authoritative for outer resources and stage deadlines; older resource tables describe source allocations. Original physical clocks, submission ABI remain in force; revised time limits are specified below. This public identity alone does not qualify a runtime or authorize execution.

Harbor budget revision d5-time-20261109-v1: execution has 1200 seconds per case; judging has 600 seconds per case; case-chain concurrency is 1. The compiler subprocess has a 600-second ceiling. Per-case compile and execution share one 1200-second scope, including wrapper overhead; rollout receives only its remaining time. Retries never renew that scope. Stage and subprocess ceilings consume the original scope; retries do not reset it. Original submission, output, callback and file limits remain in force. Original physical clocks, metrics, validity gates and fixed twelve-case denominator remain in force.
