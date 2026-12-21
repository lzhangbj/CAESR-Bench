# D5.2 完整接触插件接口

## 责任与构建

系统保留布料内部材料、惯性、物体动力学、夹持、几何候选／CCD、联合求解和通用装配。插件处理 simplex（PT/EE/PE/PP）的法向和摩擦，包括自接触，以及布料／物体到桌面的点—平面法向和摩擦。未激活的接触可为空批次，不以此删除某类接口。

四个支持 reporter 只有函数指针分派，没有作者响应回退。公开 backend 排除四个 AL 响应对象和可返回接触响应的 distance-diagnoser 对象；纯几何距离及其导数通过单独头文件提供。九个确定性对象保持原哈希。私有作者实现单独链接为 `libd52_author_contact.so`，不得进入候选包。

## 计算 ABI

`sdk/include/plugin_abi.h` 使用原生借用 CUDA view，匹配固定支持二进制、Eigen 类型布局和 C++20 工具链。四组入口分别为 `sn`、`sf`、`pn`、`pf`，各有 energy 和 assemble。维护者提供预编译支持库和通用编译工具；agent 只编译其接触模块。

- 所有回调同进程执行，使用默认 CUDA stream。借用 view 仅在本次回调有效，不能保留供后续试算使用。
- 求解器提供几何候选、当前／上一步／静止位置、厚度、激活距离和输出 sparse buffers；插件计算响应并填入相应能量、梯度和 Hessian 块。
- energy 入口只写能量；assemble 按 `gradient_only` 决定是否写 Hessian，不再固定传输 157 个数。
- 增量势能贡献已经包含必要的 dt²，不能在支持层再次缩放。量纲为能量 kg·m²、梯度 kg·m、Hessian kg；它们不是原始力或冲量。
- 原生 GPU view 使用 Y-up：公开坐标 = (native_x, -native_z, native_y)。公开轨迹／状态事件使用 Z-up。这个差异必须明示，避免为坐标转换反复复制整个设备缓冲区。
- 局部梯度按 primitive 顶点顺序填入；Hessian 的 block indices／half storage 遵循 view 及通用装配约定，作用与反作用均由响应贡献产生，系统不代写缺失的对端贡献。
- 作者插件按原路径做局部 Hessian 正定化；支持 reporter 不重复处理。候选如需此处理，可调用公开的通用 `make_spd`，不能把它当作接触响应求解器。

`contact_tabular()` 是公开驱动设置的材料表。kappa 是公开的接触刚度（固定求解库自身也读取它）；布料—桌面、物体—桌面和布料自接触的 mu 在表中为哨兵值 WB_WITHHELD = -1.0e30（定义于 `sdk/include/plugin_abi.h`；每个材料对一项，不求和、乘积或平均；绝对值不小于 1e29 的值（`WB_IS_WITHHELD(x)`）不是物理值，只表示该量被隐藏；布料—物体（布料—body）一项是你自己 params.json 中的 `friction` 数值，是你的估计，不是真实值），不是物理值；插件须自带拟合的系数。输入表只是参数，不提供响应函数。接触材料ID固定为default=0、cloth=1、body=2、table=3。

## 状态事件

`PluginSession` 要求显式声明 `stateless` 或 `stateful`。原作者接触模块声明 stateless，但仍使用求解器公开的 previous positions；该声明不等于摩擦没有历史依赖。

状态型插件提供 `event(kind, step, cloth, ncloth, body, nbody)`：reset=0、begin=1、commit=2、rollback=3。step 从 0 开始，只有 commit 推进。commit 的 float64 连续 CPU 数组是 world 真正接受后的 Z-up 几何，调用期间有效。只有状态型插件需要导出该几何；无状态路径不新增每步 CPU 拷贝。

求解器内部可多次调用 energy/assemble，插件应将已提交历史与试算临时量分开，只在 commit 更新历史。加载器检查事件顺序及已接受几何的有限性；它不能隔离同进程原生插件对自身内存的任意修改，不宣称有内存级回滚保护。错误历史更新属于候选实现错误。

