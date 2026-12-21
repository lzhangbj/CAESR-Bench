# D7.4 — 控制与观测

当前接口 `d74-fetch-recovery-online-dev-v2`。字段与顺序以 interface.json 为准；实际目标以 TASK.md、AGENT_INSTRUCTIONS.md 和 goal.json 为准。

一个动作同时控制两台机器人，共 26 维，每台为底盘前进/偏航速度 2 维、躯干升降 1 维、头部 2 维、七轴手臂 7 维、夹爪总开度 1 维。底盘范围 ±0.35 m/s、±0.7 rad/s，夹爪 0–0.08 m；关节位置范围见模型。命令速度、驱动力、接触力有界。默认手臂 PD=500/35，wrist_roll=500/8，官方力矩上限保留。

控制 20 Hz，物理子步 0.0005 s；每次必须提供双车全部字段。编码器每台 14 个位置及速度：左右轮、躯干、head pan/tilt、七轴手臂及左右夹指。滑动关节用米，旋转关节用弧度。无世界底盘或设备位姿；轮里程计可能因打滑而漂移。

每台提供头部/腕部 640×480 RGB，各 5 Hz，垂直 FOV 为 60°/65°。无深度、第三视角或地图。带真实采集 tick 和 time_s；在相邻采集之间返回上一帧，不能用当前编码器时间代替相机时间。头部可以转动。

每台三路局部接触力（N）：底盘外壳、左夹指、右夹指的接触法向力大小之和，不提供对方身份、世界接触点或全身碰撞检测。机器人自身 kinematics 和精确编译 mesh 顶点/三角面包含在 robot_model.json，仅自身部件；网格坐标位于 geom 局部框架，先应用 geom 再应用 body 变换。MuJoCo 接触采用网格凸包。

SDK 提供 observe、step、execute、get_time。observe/get_time 不推进物理，查询不会增加稳定保持时间。step/execute 返回最后实际执行状态以及 requested_actions、executed_actions、control_ticks，不返回中间本体或图像观测。每批 1–500 动作，整批预检，错误含从零开始的 action_index；非法批次全部零执行。容量支持完整精度 26 维报文；没有累计调用限额。

observe/step/execute 默认 include_images=True，也可 False 省略数组。采样仍按 5 Hz 保存状态，仅在取图时渲染；批末图像来自最近合法采集时刻。之后 observe 可取回该帧，不推进物理。成功或截止后仍可 observe/get_time 取最后状态，但不能继续动作。

request_id 相同且内容相同不会重复动作；不同内容报 retry_conflict，缓存过期报 response_expired，随后 observe 获取当前状态。服务端串行化控制；使用单个动作写入程序。重连及重启本地程序不刷新世界、累计动作或墙钟。无 reset、rewind、end_episode、动作导出。可选 `Client.finish()` 是提前停止，不是成功前置条件；`caesrbench-finish` 结束会话，若回合仍在进行则按当时状态结束并结算；本任务不使用 `caesrbench-submit`。

成功在完整动作边界自动停止，批次截断。截止在动作之间检查：已开始动作原子完成，数值/半步故障使运行无效，有效成功优先于动作后发现的超时。动作完成后的渲染失败也不允许重执行动作；保留已计步证据并将运行标记无效。

反馈由可信 feedback.json 固定，默认只开整体成功；进度和失败细节关闭。仅进度开启时公开当前到位项；任何数值分数及其变化均不直接返回，包括终态、重连和错误回复。无模型每轮倒计时注入；截止时间在会话开始时固定（见会话开头的说明），截止前约 10 分钟提醒一次，get_time 和 `caesrbench-time` 可主动查询。该墙钟时间包括思考、代码、工具、传输、渲染及仿真，不因重试或查询增加。

当前协议 `c3-runtime-v3`：`task_success` 是配置开关名；公开成功字段统一为 `success`，不再发送 `task_success` 别名。当前 SDK 发送合同哈希并核对服务回执；合同不匹配时拒绝动作。旧版本报告与冻结包保持原字段。

Actual run feedback configuration: `{"task_success": true, "task_progress": false, "task_failure_details": false, "allow_rewind": false}`.
