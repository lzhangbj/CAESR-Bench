# D6.2 材料接口

Agent 的实现范围仅为材料响应。环境用公开 `support.py`、`loads.py`、
`run_material.py` 独立求解，整个过程不注入参考形状或参考内部状态。
实际可执行配置见发布包 `protocol.json`，完整启动流程见 [开发流程](DEVELOPMENT.md)。

| 接口 | 合同 |
| --- | --- |
| `Material.initialize(n)` | 为 n 个材料积分点创建 pristine 状态；每例重新初始化 |
| `Material.trial(strain, old_state)` | 输入 `(n,3)` 应变 `[E11,E22,2E12]`；旧状态保持不变 |
| 返回 `stress` | `(n,3)`，与应变功共轭的 `[S11,S22,S12]`，单位 Pa |
| 返回 `tangent` | `(n,3,3)`，固定旧状态的应力导数；允许公开有限差分工具 |
| 返回 `state` | 候选新状态，仅平衡成功后提交；迭代失败回滚，不在全局变量积累历史 |

统一的材料参数用于所有积分点和所有历史；各点状态可因前史不同而不同。
9 层是同一材料的厚度积分，不是 9 种材料。允许不同于参考的有效状态表示。
只要独立预测准确，不要求找回隐藏公式或隐藏状态值。

薄片长 180 mm、宽 70 mm、厚 0.8 mm，夹持区 18 mm。
固定 12×6 spline spans、9 个厚度积分点、每段 32 步、7 段；
224 次接受步和初态共 225 个输出验证样本，表面采样 81×33。新连续评分排除初态；原全程 RMS 验收仍保留初态。
Newton 平衡残差 ≤2e−5 N，每步最多 200 次迭代，不自动改变步数。
弹性常数 E=200 GPa、ν=0.3。此固定离散定义 ground truth，不要求网格细化。

控制公开材料坐标下的有限矩形区域、归一化 raised-cosine 面积权重、
世界坐标总力向量与全部时间节点，节点间线性插值。区域随材料运动，力方向按世界系固定。
通道重叠按公开映射叠加；不给参考变形后的施力位置，不涉及工具接触或未知摩擦。

视频三视角标定固定；模拟坐标加 `[0,0,0.23] m` 到渲染坐标。
96 帧对应 8 秒非均匀视频节奏，使用 `frame_times.json` 映射到控制路径。
视频是准静态路径展示，不是速率相关实验。

每例有效性要求完整、有限、正确时空网格和所有步平衡成功。
可用条件同时满足：全程 RMS ≤2 mm；每个阶段 RMS ≤3 mm；
最终卸载残余 RMS ≤3 mm；六个材料区域的后续探测 RMS 均 ≤5 mm。
六区域按参考 x 三等分、y 二等分；探测取阶段 5–7。
所有注册案例均有效且均达标，才称整组可用；逐例和逐组误差仍须报告。

Time limits for new runs: 3600 seconds total development, including model calls, tools and finalization; development tools and finalization may use the original remaining deadline; no separate per-tool or packaging quota. Frozen evaluation execution has 1200 seconds per case; subsequent independent scoring has 600 seconds per case. No additional model-request-count or cumulative-model-time cap applies. See `budget.json`.

Harbor publication: active development is 3600 seconds. The deadline is fixed; one reminder line appears about 10 minutes before it. Retries do not reset it. budget.json and contract.json/harbor_stages are authoritative for outer resources and stage deadlines; older resource tables describe source allocations. Original physical clocks, submission ABI and inner learner/support limits remain in force. This public identity alone does not qualify a runtime or authorize execution.
