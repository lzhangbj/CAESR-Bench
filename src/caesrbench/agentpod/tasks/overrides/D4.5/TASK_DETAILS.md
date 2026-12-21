Current scoring is defined by TAIL_METRIC.md and tail_metric.json; the physical interface below is unchanged.

Current scoring is defined by TAIL_METRIC.md and tail_metric.json; the physical interface below is unchanged.

# D4.5 任务契约 r1（正式数据版本）

状态：本文固定 `gyro-r1` 的输入、输出与资源约定；发布检查状态见 `RELEASE_REPORT.md`。正式公开包为 `artifacts/d4_5/releases/gyro-r1/candidate/package/public`。

## Agent 任务

从已知外形、连接结构和六段两视角 RGB 运动演示，建立同一机械系统的可复用动力学预测程序。接收新初始状态和随时间变化的四路力矩，预测七个运动刚体的完整轨迹。允许通用多体动力学求解器和动力学等效的物理有效惯性模型，不要求恢复真实内部密度或逐项匹配隐藏惯性参数。

未知物理性质为各刚体质量、质心及惯性张量。关节、安装关系、重力及力矩作用方式已知。系统会耗散能量；耗散的形式和系数均不提供（the system dissipates energy; its form and coefficients are not given）。无接触切换、弹性变形、未知控制器或关节限位。理想电机只施加力矩，不规定运动速度。

以下各量有意不提供：能量耗散的形式（规律）及其全部系数；各刚体的质量、质心和惯性张量（与此前相同，`assembly.json` 中为 `"mass_properties": "unknown"`）。文件中原本出现耗散系数的位置（`assembly.json` 的 `joint_damping`）以字符串 "<withheld>" 代替；公开工具和接口不向你的程序传递这些量的数值，因此本任务不使用数值哨兵 WB_WITHHELD。占位不是物理值，只表示该量被隐藏；把占位当作数值使用是错误。请根据演示自行确定耗散的形式和系数，并把自己的模型和数值放进程序。

## 公开文件

| 文件 | 内容 |
| --- | --- |
| `scene.json` | 任务标识及几何／装配文件入口，不包含物理参数 |
| `assembly.json` | 世界固定球铰中心、载体局部安装中心与旋转矩阵、局部关节轴和重力；`joint_damping` 为 "<withheld>"（耗散的形式和系数不提供） |
| `geometry.npz` / `geometry.json` | 可见表面三角形、刚体归属、材质分类和名称；运动顶点在对应刚体局部坐标，静态顶点在世界坐标 |
| `output_times.json` | 0 至 8 秒，间隔 1/30 秒，共 241 个采样点 |
| `demos/<id>/input.json` | 演示的精确初始状态及解析控制参数 |
| `demos/<id>/{oblique,front}.mp4` | 两个同步 RGB 视角，各 720×480、30 Hz、241 帧；第 0 帧为 t=0 |
| `demos/<id>/*_camera.json` | 正交相机世界变换与尺度；front 为历史文件名，实际是补充后侧视角 |
| `sdk.py` | 纯几何正运动学、初始坐标及控制求值辅助函数；不包含惯性或动力学解 |
| `TASK_CONTRACT.md` / `METRIC_SPEC.md` | 本契约与评分说明 |

相机沿本地 -Z 观察、+Y 向上。尺度为水平视野宽度；图像左上角为原点，像素中心对应整数索引加 0.5。视频无运动模糊。全程使用米、千克、秒、弧度及牛顿米，右手坐标系、世界 +Z 向上。几何颜色是身份与表面描述，不编码质量属性。

私有内容包括参考动力学 XML、质量参数、耗散的形式和系数、内部配重构造、demo 的未来数值状态、测试响应和维护者辨识结果。Blender 动画工程及旧审阅附件也不进入输入包。维护者几何导出可以读取参考工程，但只导出静态局部表面与材质，不导出动画或惯性。

## 状态与控制

刚体顺序为 `carrier, gimbal_0, rotor_0, gimbal_1, rotor_1, gimbal_2, rotor_2`。姿态均使用主动旋转、本地到世界、四元数 wxyz。位置为刚体坐标原点，不是质心。

`initial_qpos` 长度 10：载体球铰四元数 wxyz，然后三个 `[框架角, 转子角]` 对。`initial_qvel` 长度 9：载体局部角速度三分量，然后三个 `[框架角速度, 转子角速度]` 对。转子局部轴为 Z，框架局部轴为 X；挂载旋转见 assembly。

四路控制依次为转子 A、B、C 以及框架 A 的轴向力矩；广义速度槽位为 `[4,6,8,3]`。电机在父子体间产生反作用，通过连接传递。其他自由度被动响应。

`pulses` 的每行是 `[通道, 幅值, 中心时刻, 半宽]`。令 z=(t-center)/width；|z|<1 时输出 amplitude*cos(pi*z/2)^2，否则为零。

`sinusoids` 的每行是 `[通道, 幅值, 频率Hz, 相位rad]`；0<t<6.5 时输出 amplitude*sin(pi*t/6.5)^4*sin(2*pi*frequency*t+phase)，否则为零。同一通道所有项相加。输入为连续时间函数，积分器子步应按实际时间求值，不应把 30 Hz 视频帧率当作力矩更新率。

正式输入均为静止释放，所有初始速度明确为零；载体初始姿态为 xyz 欧拉角 [5,-7,0] 度（以提供的四元数为准），框架初始角范围为 [-35,40] 度。载体初态不保证重力平衡。控制沿用 demo 的平滑脉冲和正弦形式，覆盖新的时序、多轴组合、轴向驱动和反转；单个脉冲幅值绝对值不超过 0.33 Nm、半宽 0.9–1.6 秒、中心 0.9–5.7 秒；单个正弦幅值不超过 0.20 Nm、频率 0.5–0.75 Hz。各项叠加，不能将单项幅值当作总力矩上限。

## 可执行提交接口

调用：`python main.py --public <public_dir> --input <case.json> --output <prediction.npz>`。提交目录包含 main.py 及所需冻结参数、依赖清单和简短建模说明。每次调用独立，不允许读取其他测试的响应；可以读取公开 demo，但重复拟合成本计入本次运行。

输出 NPZ 仅允许三个数值数组：

- `time`：形状 `(241,)`，与 output_times.json 一致，误差不超过 1e-9 s。
- `xpos`：形状 `(241,7,3)`，世界坐标，米。
- `xquat`：形状 `(241,7,4)`，单位四元数 wxyz。

不评分角速度与隐藏惯性参数。禁止 object 数组、非有限值、缺失帧和重复帧；四元数范数误差最多 1e-3，评分前归一化。无效输出整例计零，并保留错误原因。预测轨迹须包含准确初态（各刚体位置误差 ≤1e-6 m、姿态误差 ≤1e-4 rad）；初态不符整例无效。评分不利用 t=0 给响应加分。

## 资源与反馈

固定资源预算：16 CPU、32 GiB RAM、1 GPU、50 GiB 可写空间；模拟每例最多 20 分钟（1200 秒），相同资源；评分每例最多 10 分钟、无 GPU；提交最多 5 GiB。The development time budget is stated at the top of this instruction.所有编译、跟踪、拟合与自测计入开发预算。开发候选已通过完整隔离运行器检查；正式包的执行证据单独记录在发布报告中。

允许通用视觉、几何、线性代数、优化和多体积分库。正式 agent 环境无私有源码。开发自测只提供接口／运行诊断及 agent 自己的预测，不返回 demo 数值真值或私有误差。离线依赖随正式包固定：MuJoCo 3.3.2、OpenCV 4.10.0.84 及通用依赖；运行时快照与哈希见发布清单。无需 D4.0 对比。

## 数据使用边界

正式实例包含 6 段两视角 demo 和 12 个隐藏测试。同一实例的 demo 与测试共享未知质量属性，只有输入姿态与控制变化。当前审阅站旧视频、旧 4 个测试和 12 个开发对照探针始终为开发材料，不能作为正式隐藏测试。新实例的私有参数和随机种子不公开；正式 demo 重新模拟并渲染。站点可以展示正式 demo，但不得发布该实例的隐藏测试响应、参考模型或 Blender 动画工程。

提交根目录还须包含 `submission.json`（`{"schema_version":"1.0","command":["python3","main.py"]}`）及 `summary.md`。运行器在 command 后追加上述三个参数。公开 demo 自运行（`cd /work/submission && python3 main.py --public /public --input /public/demos/<demo_id>/input.json --output /work/<demo_id>.npz`）只返回自己的预测和运行诊断，不返回私有评分或数值真值。

Harbor publication: active development is 3600 seconds. The deadline is fixed; one reminder line appears about 10 minutes before it. Retries do not reset it. budget.json and contract.json/harbor_stages are authoritative for outer resources and stage deadlines; older resource tables describe source allocations. Original physical clocks, submission ABI and inner learner/support limits remain in force. This public identity alone does not qualify a runtime or authorize execution.
