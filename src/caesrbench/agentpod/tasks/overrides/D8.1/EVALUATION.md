# D8.1 v7 当前状态评分

四个布尔 checkpoint：guide_A、guide_B、plug_inserted、locked。四项同时成立即成功，无顺序、撤手、速度、漂移、稳定窗口或历史最高信用。

A/B 各自检查线缆有至少连续 **12 mm** 中心线进入导槽有效空间。局部 X 范围 [-25,+25] mm；Y/Z 为实际通道边界向内缩线缆半径，允许 0.25 mm 数值容差。使用整段折线与盒的连续裁剪长度，不将分离的擦碰累加。无需跨越三个截面或通道两端，不规定材料节点和方向。外侧、顶部、短于阈值的擦碰不通过。

插头就位要求相对插座轴向误差 ≤4 mm、横向误差 ≤6 mm、整体姿态误差 ≤7.5°。锁紧还要求锁环相对角 80–100°；两个凸耳前端须在对应锁耳后端之后（0.5 mm 接触容差），沿插接轴的投影与锁耳实际区域相交面积 ≥1 mm²。不以角度或包围盒重叠代替机械保持。

完成各项 checkpoint 可以获得部分分。目标是在给定时间内完成整个任务，并使用尽可能少的控制动作。只有完整成功才会获得额外的效率奖励。等待、恢复和稳定保持动作均计步；批处理不减少动作计数。具体评分公式、checkpoint 权重、效率参考尺度及数值分数不公开。开启 task_progress 时仅返回 checkpoint 状态，不返回加权进度、完成分或分数变化。

计步采用有效分支完整执行的动作数；rewind 撤销的分支不计入最终动作数。

observe 不推进物理；step/execute 在最后实际完成 action 后评分。成功不截断批次，后续失去条件会失分。最终只按动作末尾评分，不补等待。final 最多 20000 actions；服务墙钟上限 7100 s，服务超时单列为无效运行，不算正常任务零分；最大长度服务成本尚未由完整参考验证。The `final_evaluation_seconds` entry of contract.json states an earlier limit; the replay limit follows this file.

碰撞、掉线、插接失败本身不永久清零或停止。接触穿透超过 4 mm、MuJoCo 数值警告或非有限状态触发 numerical_failure，停止并报告 simulation_invalid、score=null；半个 action 不计步，状态回到最后完整 action。开发可 rewind 到有效状态或 reset；最终无恢复。4 mm 为保留的数值保护，不是任务失败处罚，阈值适用性仍受工程验证范围限制。基础设施故障也不计普通零分。没有被接受的提交（显式提交，或会话结束时的自动提交）时记录 no_submission，任务成绩不存在（score=null），汇总必须单列。

Runtime feedback follows INTERFACE.md; formulas here describe internal evaluation. Development rewind requires permission.

Numerical scoring formulas, checkpoint weights, efficiency reference scales and numerical scores are not disclosed. When task_progress is enabled, feedback exposes checkpoint states only, without weighted progress or score changes.
