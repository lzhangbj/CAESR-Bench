# D7.1 在线操作接口

在隔离运行环境中使用 Python：

```python
from c3_client import Client, observation_from, rgbd
c = Client()
o = observation_from(c.observe())
a = c.action(left_arm=o['left_position'][:7],
             left_hand=o['left_position'][7:],
             right_arm=o['right_position'][:7],
             right_hand=o['right_position'][7:])
r = c.execute([a] * 5)
```

上述例子只保持当前关节目标，不是解法。`step(a)` 执行 20 ms，`execute` 每批最多 100 条动作；两臂和双手同时推进。目标角为弧度，所有字段都必须给出，具体范围、顺序见 `interface.json`。机械臂目标变化率上限 0.5 rad/s，手部 1 rad/s；伺服有有限力矩及重力补偿。这是目标变化率，不是实际关节速度的硬限制。

动作字段使用 Python list，元素使用内置 `float`/`int`；NumPy 计算结果请先用 `.tolist()` 或 `[float(x) for x in values]` 转换，避免 SDK 的数值类型校验拒绝。

可以运行自己的局部规划、运动学和反馈程序；`robot_model.json` 提供自身关节、刚体、驱动力矩和几何参数，没有外部零件位姿或场景 CAD。`camera_calibration.json` 提供相机内外参，使用米与弧度，四元数为 wxyz。

两路 RGB：side 固定侧视相机和 right_wrist 右腕相机，均为 640×480。没有深度。图像每 5 个控制 tick 采样，即 10 Hz；观察不会推进物理，帧包含采样 tick、时间和 fresh 标记。批量动作的中间观察省略图像，末帧按声明采样时刻返回。支持 `observe(include_images=False)` 和 `execute(actions, include_images=False)`，需要时再取图像。`rgbd` 的 depth 返回 None。

本体与载荷为 50 Hz：每侧 23 个关节位置、速度、执行器力矩，腕部六维力/力矩，四指局部法向接触载荷（食指、中指、无名指、拇指）。不会给出接触对象身份、零件位姿、初态配置答案或总分/效率分。

成功条件连续满足 1 秒后自动结束。`c.finish()` 可提前结束当前回合并返回经过反馈开关过滤的终态回执；结束后不能继续动作。reset、世界状态查询和非法动作均被拒绝，非法动作不推进物理。重连不会生成新世界或新预算。动作规格以 `c.spec` 为准；墙钟截止时间在会话开始时固定，见会话开头的说明，可用 `caesrbench-time` 查看，任何操作都不会延长；预算包含模型思考、代码和传输时间。

当前版本提供可选 `robot_kinematics.py`。`Kinematics.from_file()` 读取公开机器人模型；`positions_from_observation(o)` 将关节观察变成命名字典；`forward(q)` 返回自身各刚体的世界位置和旋转；`solve_arm(side, q, target_position, target_rotation)` 返回候选七关节目标、位置/旋转残差和 success 标志。它不发送动作，不提供工具位姿、抓法、碰撞规划或手指目标。IK 失败时不会保证可达；即使 IK 成功，路径碰撞和接触仍需自己判断。

当前物理修订为 `d71-quick-contact-v2`，积分步长为 0.5 ms，控制周期仍为 20 ms。图像按需渲染并缓存；仅返回最新声明采样时刻的图像，不为省略的中间观察渲染全部帧。`observe()` 和 `finish()` 不推进物理，最终稳定保持必须执行实际控制 tick。

提交与通信：无需上传文件；完整成功自动结束回合，会话随之自动结束；`c.finish()` 可提前结束回合并按当前状态结算；`caesrbench-finish` 结束会话，若回合仍在进行则按当时状态结束并结算；本任务没有提交文件，也不使用 `caesrbench-submit`。每次只使用一个 SDK 动作写入者；请求包含 episode/tick 校验和幂等 request ID，断线重试不会重复执行已接受动作。若超时结果不明确，先调用 `observe()` 恢复、检查当前状态，再发新动作，不要用新 request ID 盲目重发移动。

终态报告包含 `valid`、`physics_revision` 和 `content_version`。非法输入为可恢复错误；求解器告警或非有限物理状态则结束为无效运行，`valid=false`，不能作为有效的 0 分任务结果。当前内容版本为 `d71-quick-service-contract-v4`。

当前协议 `c3-runtime-v3`：公共包携带合同哈希，SDK 与服务身份不符时拒绝操作。`feedback.json` 默认 task_success=true、task_progress=false、task_failure_details=false，allow_rewind 必须为 false。公开成功字段为 `success`；可选进度仅提供 checkpoint 状态。总分及效率分只进入可信评估报告，公开结束、错误和重试路径均不返回。历史 v3 的终态公开分数行为不适用于当前 v4。

Actual run feedback configuration: `{"task_success": true, "task_progress": false, "task_failure_details": false, "allow_rewind": false}`.
