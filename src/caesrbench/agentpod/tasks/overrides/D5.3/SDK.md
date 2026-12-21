## 单位、状态与控制

全部使用 SI。二维向量顺序为 `(x,z)`，z 向上；角度以平面 x 轴为零，正向从 +x 转向 +z；角速度单位 rad/s。轴编号 0 为左侧驱动轴，1 为右侧输出轴，2 为中间张紧轮转轴。

| 状态字段 | shape | 语义 |
| --- | --- | --- |
| `x` | `(58,2)` | 按材料身份排序的滚子中心，m |
| `v` | `(58,2)` | 滚子平动速度，m/s |
| `angle` | `(3,)` | 三个轮的连续、未取模转角，rad |
| `omega` | `(3,)` | 三个轮的角速度，rad/s |
| `idler` | `(2,)` | 张紧轮中心 z 和竖向速度；中心 x 固定为 0 |
| `spin` | `(58,)` | 滚子自身角速度，rad/s |

链节连接 i 与 `(i+1) mod 58`。提供已条件化的全部上述初态；不在 agent reset 中运行私有接触求解，不使用隐藏条件化轨迹、预载或原生接触缓存。仅 t=0 数值状态可提供，未来数值真值不可提供。

控制是有限浮点数组 `K x 3`，列为 `[t, input_torque, output_brake_magnitude]`；时间严格递增、覆盖请求区间，制动幅值非负。控制线性插值，轮轴响应不规定。驱动转矩直接作用于轴 0；轴 1 的已知制动为 `-brake * tanh(omega[1]/0.06)`，保证制动不主动驱动静止输出轴。其他已知轴阻尼和张紧力见组件参数，不隐藏其系数。

## 已知组件与 agent 接触

`ComponentConfig` 提供几何、质量、惯量、内部连接、重力相关装配、轴阻尼和张紧弹簧阻尼所需参数。没有目标接触刚度、阻尼、摩擦或滑移正则化的默认值。

基础支持提供圆的有符号距离/法向查询、已知内部力，以及注入回调的通用显式中点积分器。它不提供组装好的啮合管理器、接触候选选择、传动比约束或运动路径。`no_contact` 是明确不传递接触力的空实现，不是可通过任务的解。

目标接触对包括：每个滚子与左链轮、右链轮、张紧轮。agent 负责接触几何判断、接触激活/释放、表面相对速度、响应/摩擦，以及链条平动、滚子自转、轮轴和张紧平移的反作用。已知链节连接不是另一种待推断交互。

Numba 回调签名：

```python
contact_fn(x, v, angle, omega, idler, spin,
           component_parameters, contact_parameters,
           forces, torques, spin_torques)
    -> (idler_vertical_force, stats, contact_ids)
```

- 前六个状态数组及两组参数只读。回调不得改变状态、文件、全局缓存或控制；v0.1 采用无隐藏历史的力回调。
- `forces` 为 `(N,2)`，已经含重力和已知内部力，回调在其上累加接触力；`torques (3,)` 和 `spin_torques (N,)` 初始为零，分别累加轮与滚子接触力矩。
- 返回的竖向力是作用于张紧轮的接触反力，单位 N；水平固定轴/导轨约束由已知支持承担。
- `stats (4,)` 为 `[最大穿透m, 平均绝对滑移m/s, 活跃primitive数, 法向力总量N]`；`contact_ids (N,3)` 为 int16 诊断，`-1` 无接触、`-2` 根圆/张紧圆，其余为齿编号。多个 primitive 同时接触时该表只保留最后一个 ID，不能当完整接触清单。
- 诊断由候选实现提供，不能作为可信评分或有效性证据；正式评测应从输出几何独立检查。不要求 agent 输出参考接触标签。
- `contact_parameters` 为 agent 自己定义的有限一维数组；支持包不解释其含义。参考私有参数仅由维护者适配器传入。
- 为高频积分，默认回调需支持 `numba.njit`。该组件接口是可选实现路径；正式提交契约不限制正确替代算法。需要额外物理历史状态的解须显式定义 reset 与序列化，不能借用隐式全局状态。

`component_parameters` 顺序固定为：`pitch, teeth, spacing, height, roller, tooth_radius, root_radius, idler_radius, node_mass, link_k, link_c, inertia, drag, idler_mass, idler_k, idler_c, idler_rest, idler_inertia, radius, hinge_k, hinge_c`。维护者适配器负责从旧参数布局转换，不向 agent 暴露旧参考参数向量。

## 生命周期与输出

```python
sim = Simulator(ComponentConfig(), contact_fn, agent_parameters)
sim.reset(initial_state_dict)
trajectory = sim.step(controls, frames=384)
current = sim.output()
```

- `reset` 深拷贝全部初态，时钟归零；`output` 返回副本。
- `step` 的 `frames` 为正整数，表示推进的输出间隔数；返回 `frames+1` 个采样，包含区间起点。相邻调用拼接时删除后一段的重复起点。
- 默认输出 48 Hz。步长按 `stride=round(1/(fps*dt))` 调整至每输出间隔整数个中点子步，实际 `dt=1/(fps*stride)`；默认约 5 μs。输出时间按整数 frame 计算。
- 输出包含上述六个状态字段和 `time`，以及维护者诊断字段。开发版 P3 的观测采样、NPZ 字段和评分协议见 [公开任务说明](TASK.md)；正式资格仍待完成。
- 缺 reset、非法 shape、非有限输入、非递增控制、负制动或区间覆盖不足须报错。非有限模拟输出报错，不推进保存的状态；不得静默补帧。
- 当前开发预算最多 3600 秒，开发终端可见一块 H100 GPU；隔离回放每案例最多 1200 秒、16-CPU affinity。这不是 cgroup CPU 配额认证。结构检查同时验证数值绝对值不超过 1e6；通过不代表几何或运动准确。

Harbor publication: active development is 3600 seconds. The deadline is fixed; one reminder line appears about 10 minutes before it. Retries do not reset it. budget.json and contract.json/harbor_stages are authoritative for outer resources and stage deadlines; older resource tables describe source allocations. Original physical clocks, submission ABI remain in force; revised time limits are specified below. This public identity alone does not qualify a runtime or authorize execution.

Harbor budget revision d5-time-20261109-v1: execution has 1200 seconds per case; judging has 600 seconds per case; case-chain concurrency is 1. Stage and subprocess ceilings consume the original scope; retries do not reset it. Original submission, output, callback and file limits remain in force. Original physical clocks, metrics, validity gates and fixed twelve-case denominator remain in force.
