# D7.5 公开接口 — dev-v12（开发候选）

沿用 dev-v10 的右肩俯仰初态与 home target 为 −1.0 rad（dev-v5 为 +0.12 rad），其余初始控制量不变。机器人保留 dev-v9 的头颈比例与相机位置；没有自动归位或挥拍；refresh_ball 不恢复姿态。

在隔离工作目录运行 Python，`/public` 包含 SDK、interface.json、scene.json、robot_model.json 与 camera_calibration.json。先读取规格文件。一个连续世界，断线重连不重置时间或成绩。

```python
import sys
sys.path.insert(0, '/public')
from c3_client import Client, observation_from, rgbd
c = Client(timeout=180)
o = observation_from(c.observe())
a = c.spec.action_dict(o['applied_target'])
# a 是合法动作示例；这里只构造，不消耗唯一 episode。
# 两路图像，depth 为 None
rgb, depth = rgbd(o, 'head_rgb', c.spec)
```

动作字典恰好包含 `joint_targets_rad`（19 个 rad）和 `gripper_opening_m`（1 个 m）。顺序为腰 yaw/roll/pitch；左右臂分别 shoulder_pitch/roll/yaw、elbow、wrist_roll/pitch/yaw；最后新增 neck_yaw_joint、neck_pitch_joint。旧 18 维总动作不被接受。合法范围来自 interface.json，非有限值、超范围、错误字段及无效批量在推进前拒绝。

控制周期 0.02 s；物理步长 0.0001 s。目标限速腰 1 rad/s、双臂 4 rad/s、夹爪 0.10 m/s。这是伺服目标变化率，不是实际关节速度硬上限。全部执行器有限出力；夹爪开口 0–0.06 m；无隐藏重力补偿。姿态可以有重力造成的跟踪误差。

`scene.json.robot.effort_limits` 按相同 20 通道顺序声明有限出力范围，前 19 项为关节总执行器力矩（Nm），最后一项为夹爪腱执行器力（N）。夹爪腱长度是两侧滑动关节位移之和，即总内开口；最后一项不是“左右手指力的和”。限幅后的出力可通过 actuator_force 核对。

`scene.json.robot.tool_frames` 声明两个静态工具参考系。`grip_center` 固定于 `gripper_base`，局部位置 (0.075, 0, 0) m，接近轴 +X、张合轴 ±Y；它只是几何参考点，不表示球的位置或自动抓取姿态。`paddle_center` 固定于 `right_tool_mount`，局部位置 (0.18, 0, 0) m，拍面法向为 ±Y。这些参考系随机器人运动；世界坐标应由实际测得的关节位置计算。applied_target 是伺服目标，不是已经到达的关节位置。

头部 RGB 为 960×720、垂直视场 85°；左腕 RGB 为 640×480、垂直视场 65°，两者，每 2 个控制 tick 更新，即仿真时间 25 Hz；这不承诺墙钟实时。frame.tick/time_s/fresh 标示采样时刻，奇数 tick 返回上一帧。observe 不推进物理。每次新建客户端或启动新的控制进程后，先调用 observe() 同步当前 episode/tick，再发送动作。共享 SDK 虽有 include_images 参数，D7.5 不支持 include_images=False，会返回 observation_options；减少中间渲染应使用 execute 批量动作。execute 每批 1–20 个动作，只返回最后实际执行状态的 observation（含图片），不返回中间本体或评分；想逐步检查可用 step。回执包含 requested_actions、executed_actions、control_ticks。整批先验证，非法成员返回从 0 开始的 action_index，整批零执行。成功、截止或故障截断剩余动作。内部在采样时保存独立状态快照，仅当 observation 需要图像数组时才执行渲染；批量中间省略的图像不生成。奇数 tick 仍使用上一采样时刻的机器人、球与目标灯圈状态，重复 observe 复用缓存。

本体信息：joint_position_rad、joint_velocity_rad_s、applied_target、actuator_force（19 Nm + 1 N）、gripper_opening_m、motor_saturated。没有球位置、速度、自旋、接触对象、实时抓取分类或轨迹预测。feedback 始终包含 current_target、terminated、can_continue、valid。可信 feedback.json 固定 task_success / task_progress / task_failure_details，默认 true / false / false；allow_rewind 必须为 false。task_success 开关控制 success 字段；进度开关控制 hits 和 checkpoints.hole_1/2/3。任何数值分数及其变化均不直接返回。current_target 属于任务目标，不随进度开关隐藏。完整规则见 EVALUATION.md。

任务特定扩展为正式 SDK 方法：

```python
remaining = c.get_time()  # elapsed_seconds / remaining_seconds / deadline_monotonic
reply = c.refresh_ball()  # 使用最近一次回执同步的 episode/tick
if reply['ok']:
    o = observation_from(reply)
else:
    print(reply['error'])  # spawn_blocked 等；按回执决定后续操作
```

observe 和 get_time 不推进物理；新进程先 observe 同步。SDK 自动同步换球成功回执的 tick。禁止 reset/rewind，禁止代理开启反馈开关。没有累计请求数配额。

刷新成功只替换球，随后按照现有伺服目标推进一个普通控制 tick；得分、机器人 qpos/qvel 和目标在替换瞬间保持。刷新失败不删除旧球、不推进物理，但调用仍消耗 active wall-time。同一 request_id 同一参数重试至多执行一次；过期回复也不重执行；不同参数复用 ID 被拒绝。使用当前 episode_id 和 expected_tick，stale_tick 时先 observe。

三洞完成自动结束，会话随之自动结束，无需 finish 或文件，也不使用 `caesrbench-submit`；`Client.finish()` 只用于可选提前停止；`caesrbench-finish` 结束会话，若回合仍在进行则按当时状态结束并结算。finish 不补球的飞行时间。完成/超时后禁止动作与刷新。数值或基础设施故障属于无效运行，不以自动刷新掩盖。active wall-time 截止时间在会话开始时固定，见会话开头的说明，可用 `caesrbench-time` 查看，任何操作都不会延长；无总 tick 硬上限。截止前约 10 分钟提醒一次，不逐轮注入倒计时；get_time 和 `caesrbench-time` 可主动查询。规则与物理故障边界见 EVALUATION.md。

头部为实际两轴机构：yaw 正向左转，pitch 正向低头；head_rgb 挂载 moving_head，外参随实测腰部和颈部关节位置改变。scene.json.robot.head 声明范围、构造与质量，robot 中完整 kp/kv、出力和限速按 20 通道发布。


## v12 采样、几何与回执补全

每个相机 frame 新增 `sampled_proprioception`，含该帧的 tick、time_s、19 个 joint_position_rad 及 gripper_opening_m。它们与 RGB 来自同一快照，用于结合公开运动学和相机标定重建拍摄时的外参；顶层本体字段仍是当前 tick。observe 不刷新旧采样，奇数 tick、批次末态和重连均遵守此规则。

robot_model.json 的 meshes 表提供编译后的 SI 网格顶点、三角面和内容哈希，geom.mesh_ref 引用该表。顶点已经应用原始缩放与 mesh 居中处理，只需再应用公开 geom 变换，不重复应用源文件变换。MuJoCo 的 mesh 碰撞使用凸包，表面三角面同时描述视觉形状；碰撞 masks、margin、gap 和机器人 body 排除对公开。world_geoms 包括托座、墙体和收集结构等固定几何；apertures 给出实际孔口 YZ 顶点与墙前后 X 平面。没有动态球位姿附件。

已认证的动作请求在执行或拒绝时均返回 requested_actions、executed_actions、control_ticks、episode_id、terminated、can_continue。缺少 action 或 actions 非列表时 requested_actions=null；长度非法但为列表时返回实际请求长度。拒绝执行为 0。response_expired 表示旧回复已退出缓存，本次执行为 0，original_executed_actions 标识原请求已执行数；应 observe 同步，不能当作原动作未执行。SDK 本地拒绝只提供最后同步的 tick，并标记 source=local_validation，不声明远端当前终态。

正式启动在 active 计时前检查真实场景、两路首帧、同一渲染进程的独立后续帧、初态恢复与正式代理通信，使用 Blender 4.5.3 LTS。仅符合分类的启动渲染故障在清理后换节点重试，至多三次含首次；已激活的 episode 不重启、不重放。启动时限是工程上限，细项记录在可信 startup 报告，不是额外 agent 操作时间。

当前协议 `c3-runtime-v3`：`task_success` 是配置开关名；公开成功字段统一为 `success`，不再发送 `task_success` 别名。当前 SDK 发送合同哈希并核对服务回执；合同不匹配时拒绝动作。旧版本报告与冻结包保持原字段。

Actual run feedback configuration: `{"task_success": true, "task_progress": false, "task_failure_details": false, "allow_rewind": false}`.
