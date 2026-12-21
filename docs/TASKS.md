# Tasks

CAESR-Bench has 60 tasks: four categories (C1 Reconstruction, C2 Simulation,
C3 Control, C4 Diagnosis), three task families each (D1–D12), five tasks per
family. Each task family is described on the
[project page](https://caesr-bench.github.io).

| Column | Meaning |
|---|---|
| Dev GPUs | GPUs used during development: the agent container, plus the simulator or target container where the task has one |
| Eval GPUs | GPUs one evaluation container or case uses; `0` means CPU only |
| Data | `yes`: in the public dataset. `on request`: in the restricted dataset ([MATERIALS.md](MATERIALS.md#restricted-tasks)) |

| ID | Cat. | Title | Dev GPUs | Eval GPUs | Data |
|---|---|---|---|---|---|
| D1.1 | C1 | Reconstruct a tabletop scene | 1 | 1 | yes |
| D1.2 | C1 | Reconstruct a complex object | 1 | 1 | yes |
| D1.3 | C1 | Reconstruct a furnished room | 2 | 2 | on request |
| D1.4 | C1 | Reconstruct two people in a fixed pose | 1 | 1 | on request |
| D1.5 | C1 | Reconstruct an outdoor scene | 2 | 2 | yes |
| D2.1 | C1 | Reconstruct objects and continuous motion | 1 | 1 | yes |
| D2.2 | C1 | Reconstruct a ball, block, and domino sequence | 1 | 1 | yes |
| D2.3 | C1 | Reconstruct hands manipulating a hinged object | 1 | 1 | on request |
| D2.4 | C1 | Reconstruct two people in motion | 1 | 1 | on request |
| D2.5 | C1 | Reconstruct a moving traffic scene | 1 | 1 | on request |
| D3.1 | C1 | Build a rocky trail landscape | 1 | 0 | yes |
| D3.2 | C1 | Build a furnished workshop | 1 | 0 | yes |
| D3.3 | C1 | Build a pose-configurable humanoid | 1 | 0 | yes |
| D3.4 | C1 | Animate a twirling dress from sketches | 1 | 0 | yes |
| D3.5 | C1 | Reconstruct and rig a galloping horse | 1 | 0 | yes |
| D4.1 | C2 | Model a plant bending under force | 1 | 1 | yes |
| D4.2 | C2 | Model a pneumatic motion platform | 1 | 1 | yes |
| D4.3 | C2 | Model cloth pulled at two points | 1 | 1 | yes |
| D4.4 | C2 | Model water driven by two pistons | 1 | 1 | yes |
| D4.5 | C2 | Model a multi-gyroscope assembly | 1 | 1 | yes |
| D5.1 | C2 | Model rigid-body contact and friction | 1 | 1 | yes |
| D5.2 | C2 | Model cloth carrying an object | 1 | 1 | yes |
| D5.3 | C2 | Model chain engagement and tensioning | 1 | 1 | yes |
| D5.4 | C2 | Model a quadruped towing a cart | 1 | 0 | yes |
| D5.5 | C2 | Model fluid and floating bodies together | 1 | 1 | yes |
| D6.1 | C2 | Model compaction after repeated impacts | 1 | 1 | yes |
| D6.2 | C2 | Model a sheet's bending and twisting history | 1 | 0 | yes |
| D6.3 | C2 | Model tires with evolving pressure and heat | 1 | 0 | yes |
| D6.4 | C2 | Model structural deterioration across earthquakes | 1 | 0 | yes |
| D6.5 | C2 | Model permanent stretching of a thin sheet | 1 | 0 | yes |
| D7.1 | C3 | Replace a mixer drivetrain | 2 | 0 | yes |
| D7.2 | C3 | Get a humanoid up from the floor | 2 | 0 | yes |
| D7.3 | C3 | Reverse a two-trailer truck into a bay | 2 | 0 | yes |
| D7.4 | C3 | Recover equipment with two mobile robots | 2 | 0 | yes |
| D7.5 | C3 | Send a ball through three holes | 2 | 0 | yes |
| D8.1 | C3 | Route and lock a keyed cable | 2 | 1 | yes |
| D8.2 | C3 | Lift a box onto a shelf | 2 | 1 | yes |
| D8.3 | C3 | Land an unpowered aircraft | 2 | 1 | yes |
| D8.4 | C3 | Install a beam with a crane | 2 | 1 | yes |
| D8.5 | C3 | Pass through two interlocked doors | 2 | 1 | yes |
| D9.1 | C3 | Reorient a cuboid within a robot hand | 2 | 1 + 1 | yes |
| D9.2 | C3 | Carry a box through a narrow corridor | 2 | 1 + 1 | yes |
| D9.3 | C3 | Dock with a rotating space station | 2 | 1 + 1 | yes |
| D9.4 | C3 | Deliver a suspended load through gates | 2 | 1 + 1 | yes |
| D9.5 | C3 | Drive a tracked robot across difficult terrain | 2 | 1 + 1 | yes |
| D10.1 | C4 | Diagnose a changed workbench | 1 | 0 | yes |
| D10.2 | C4 | Diagnose a changed sweeping robot | 1 | 0 | yes |
| D10.3 | C4 | Diagnose an aircraft in shared wind | 1 | 0 | yes |
| D10.4 | C4 | Diagnose a vehicle on a forest road | 1 | 0 | yes |
| D10.5 | C4 | Diagnose a pneumatic soft gripper | 1 | 0 | yes |
| D11.1 | C4 | Diagnose a rod through manipulation | 2 | 0 | yes |
| D11.2 | C4 | Diagnose a two-arm insertion system | 2 | 0 | yes |
| D11.3 | C4 | Diagnose a bottle and threaded cap | 2 | 0 | yes |
| D11.4 | C4 | Diagnose a powered boat from onboard views | 2 | 0 | yes |
| D11.5 | C4 | Diagnose a rigid object with a robot arm | 2 | 0 | yes |
| D12.1 | C4 | Calibrate a self-balancing robot | 2 | 2 | yes |
| D12.2 | C4 | Calibrate humanoid joint drives | 2 | 2 | yes |
| D12.3 | C4 | Calibrate quadruped foot properties | 2 | 2 | yes |
| D12.4 | C4 | Calibrate a flexible panel | 2 | 2 | yes |
| D12.5 | C4 | Calibrate ball–tray contact | 2 | 2 | yes |
