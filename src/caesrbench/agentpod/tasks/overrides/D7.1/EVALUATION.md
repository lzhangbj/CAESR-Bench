# D7.1 快换维护评分

接口为 50 Hz。默认在线观察不提供 checkpoint、物体位姿或装配真值；task_progress 开关仅允许 checkpoint 状态。

四个 checkpoint，在实际执行的 50 Hz 控制边界首次满足条件后记住，本回合后续退化不会扣除已获得的 checkpoint 信用，不重复计分：

1. **开盖**：检修盖铰链角达到 0.7 rad（约 40.1°）。初始闭盖不计分，轻微掀动不计分。
2. **旧件归还**：旧传动总成放到标有 REMOVED 的归还托盘指定位置，位置误差小于 4 mm。这里不是机头内的新件安装承座。
3. **新件换好**：独立备用传动总成装入机头承座，位置误差小于 2 mm、姿态误差小于 5°，同时旧件离开承座超过 60 mm。
4. **合盖**：当前新件换好、旧件已归还，且检修盖铰链角绝对值小于 0.03 rad（约 1.72°）。空机或只装回旧件后合盖不计此分。

各 checkpoint 独立记录，不强制先拿旧件归还分才能拿新件安装分；合盖分有上述当前状态前提。checkpoint 不额外要求保持窗口，不能把 checkpoint 信用当成稳定抓握或最终成功的证明。位置以模块把手中心对应的刚体原点测量，方向以模块盒体的装配方向测量。

**完整成功仍要求正确终态。** 四个 checkpoint 均已获得，而且新件正确安装、旧件正确归还、盖板关闭必须在当前状态同时满足；双手与场景物体没有接触（含 0.2 mm 接触裕量），所有广义速度绝对值小于 0.05（平移 m/s、转动 rad/s），并在控制边界连续保持至少 1 秒，才自动结束并获得效率分。之后掉件、移走旧件或重新开盖会阻止成功，已经拿到的 checkpoint 信用仍保留。观察与显式 finish 不推进 checkpoint 或稳定窗口。

完成各项 checkpoint 可以获得部分分。目标是在给定时间内完成整个任务，并使用尽可能少的控制动作。只有完整成功才会获得额外的效率奖励。等待、恢复和稳定保持动作均计步；批处理不减少动作计数。具体评分公式、checkpoint 权重、效率参考尺度及数值分数不公开。开启 task_progress 时仅返回 checkpoint 状态，不返回加权进度、完成分或分数变化。

计步单位为已执行的 20 ms 控制 tick。没有累计动作数上限；活跃墙钟截止时间在会话开始时固定，见会话开头的说明，可用 `caesrbench-time` 查看，任何操作都不会延长。

普通碰撞、滑脱不自动失败，物理后果继续保留。非法动作在执行前拒绝且不推进物理。求解器警告或非有限状态属于无效运行，终态明确标记 `valid=false`；原始总分和效率分为 0，不记成功，并由 evaluation/metric 排除出有效任务成绩，不能当作一次普通 0 分失败。成功自动结束或显式提前 finish 后，不能继续动作、reset 或提交另一次回放。


Numerical scoring formulas, checkpoint weights, efficiency reference scales and numerical scores are not disclosed. When task_progress is enabled, feedback exposes checkpoint states only, without weighted progress or score changes.
