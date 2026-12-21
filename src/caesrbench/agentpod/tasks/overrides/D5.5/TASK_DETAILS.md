# D5.5 — 流体与自由浮体的双向交互

状态：本文为维护候选的插件提交合同，评分见 [EVALUATION](EVALUATION.md)。既有冻结 GPU 交付和历史 pilot 属于旧评分版本，不作为维护候选已验收声明；组件边界见 [SUPPORT_BOUNDARY](SUPPORT_BOUNDARY.md)。

## 任务

构建一个可重复使用、具有连续状态的模拟器。给定水缸、两端活塞、三个自由浮体的几何与初始状态，以及活塞控制，预测水体分布和所有浮体的后续运动。控制是输入，不要求规划活塞动作。

场景采用已确认的高缸壁透明水缸、两端相向活塞、不对称三角柱、立方体及细长方体。示范包含波浪传播、水平移动、旋转/翻转和浮体交互；后续测试组合示范中已出现的机制，不靠增加未知物理机制制造难度。当前固定 GPU 参考配置，见 [候选配置](REFERENCE_CONFIG.md)。

## 提供什么

- 视觉与碰撞几何、物体标识、质量、质心、完整惯量张量；这些数据必须来自最终几何，不用包围盒近似替代三角柱惯量。
- 单位、坐标系、重力、流体内部物性、精确初态和必要准备历史，以及已知活塞位移函数和解析速度。
- 流体内部压力/黏性计算、刚体自由推进、通用邻域与几何查询、通用线性代数工具。组件不包含自由浮体引起的流体边界响应或接触求解。
- 公开示范的同步 RGB、相机与时间戳、控制输入。不给示范未来数值真值、参考力或私有评分反馈。
- 明确的时间设置、输出要求、环境与预算；资源见 [SDK](SDK.md)；开发时间预算由会话开始时的说明给出。

## agent 实现什么

1. 随浮体运动更新的流体边界响应，包括其对压力/速度计算的影响。
2. 水与浮体之间的力、反力及力矩交换，避免只推物体却不改变水体。
3. 浮体之间以及浮体与墙/活塞的接触建立、解除和响应。
4. 保持交互与状态连续一致。组件提供迭代和推进调度，插件在规定回调内同步交互贡献与状态。

接触保留为 agent 工作，延续 D5.5 原提案；几何公开，通用查询不自动产生接触冲量。接触系数不公开：系统提供各组件（水体内部求解、墙与活塞的流体响应、刚体自由推进、接触检测），但物体之间交互的系数（浮体–浮体、浮体–墙、浮体–活塞接触的摩擦、恢复系数和接触刚度）不提供。这些量有意不提供：文件中以字符串 "<withheld>" 代替；接口必须向你的代码传数时传哨兵值：数值接口中绝对值不小于 1e29 的数不是物理数值，只表示该量被隐藏。本任务接触查询中被隐藏的是摩擦、恢复系数和接触刚度，实际传入 friction = -1.0e30（两物体值之和）、restitution = +1.0e30（两物体值之积）、stiffness = -1.0e30；sdk/interface.h 定义 WB_WITHHELD（-1.0e30）和 WB_IS_WITHHELD(x)（|x| >= 1e29）。二者都不是物理数值，只表示该量被隐藏；须根据示范自行确定这些量，并在程序中使用自己的数值；把占位值当作数值使用是错误。若后续决定提供接触求解，需要明确修订合同，不能静默改变任务边界。

可以在插件接口内采用等效响应算法，不要求复现参考引擎的私有压力变量或具体实现。水体评分不依赖粒子身份，不代表当前 runner 接受独立程序。支持组件不是完整世界的 next-state 黑盒。流体内部动力学由组件提供，D5.5 着重考察自由物体的相互作用。

## 提交与输出

提交 GPU 交互实现 `fluid.py` 与 `contact.cpp`，并附方法说明；接口见 [SDK](SDK.md)。当前已验收的 runner 仅支持此插件入口。每个测试从公开初态重新开始，推进期间不能在输出帧重置状态。

输出所有自由浮体的位姿与线/角速度，以及带体积权重和速度的水体空间样本。采用刚体对应表面点与表示无关的水体观测进行评价，不逐粒子匹配参考身份。固定墙和活塞属于输入，不作为预测得分对象；t=0 不计预测分。

评分公式、尺度和聚合已在 [EVALUATION.md](EVALUATION.md) 声明；当前包含六个完整公开 demo 和十二个核心 test（普通/挑战各六个、每例权重 1/12）。历史诊断毫米阈值不自动成为评分容差。

## 开发与信息边界

私有测试另设控制，在开发阶段不提供其未来响应。公开 Sites 用于作者人工审阅，不等同于最终 agent 输入包；冻结 agent 包已有独立 manifest 文件白名单。

命令在普通终端中运行；公开 demo 运行器为 `run_demo DEMO_ID [时长]`；PNG 请自行查看。总开发时间 3600 秒，包含模型调用、编译、运行和工具；不另设请求数、token 或 demo 次数预算。完整约定见 [SDK](SDK.md)。

Harbor publication: active development is 3600 seconds. The deadline is fixed; one reminder line appears about 10 minutes before it. Retries do not reset it. budget.json and contract.json/harbor_stages are authoritative for outer resources and stage deadlines; older resource tables describe source allocations. Original physical clocks, submission ABI remain in force; revised time limits are specified below. This public identity alone does not qualify a runtime or authorize execution.

Harbor budget revision d5-time-20261109-v1: execution has 1200 seconds per case; judging has 600 seconds per case; case-chain concurrency is 1. The compiler subprocess has a 600-second ceiling. Per-case compile and execution share one 1200-second scope, including wrapper overhead; rollout receives only its remaining time. Retries never renew that scope. Stage and subprocess ceilings consume the original scope; retries do not reset it. Original submission, output, callback and file limits remain in force. Original physical clocks, metrics, validity gates and fixed twelve-case denominator remain in force.
