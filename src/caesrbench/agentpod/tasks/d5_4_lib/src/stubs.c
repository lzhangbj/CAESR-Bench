// d54support stubs.
//
// The collision pipeline (engine_collision_*.c, GJK/EPA, SDF, convex/primitive/box), ray casting
// (engine_ray.c), plugins (engine_plugin.cc), the thread pool (src/thread) and the XML/user
// compiler are NOT compiled. The symbols the remaining engine files still reference are defined
// here. mj_collision keeps exactly the work the stock function does before its
// "contacts disabled" early return (stock 3.3.7 engine_collision_driver.c:253-272), so outputs
// are unchanged; it never creates a contact whatever the model flags say. Every other stub is
// unreachable for this model (no sensors, plugins or thread pool) and raises an engine error.

#include <string.h>

#include <mujoco/mujoco.h>
#include "engine/engine_memory.h"
#include "engine/engine_util_errmem.h"

void mj_collision(const mjModel* m, mjData* d) {
  // reset the size of the contact array and invalidate efc arrays
  d->ncon = 0;
  d->parena = 0;  // resetArena(d) with ncon == 0
  mj_clearEfc(d);

  // reset the visualization flags
  if (m->vis.global.bvactive) {
    memset(d->bvh_active, 0, m->nbvh);
  }
  // no broadphase, no narrowphase: there is no collision code in this library
}

#define D54_UNAVAILABLE(ret, name, args) \
  ret name args { mju_error("d54support: " #name " is not available"); for (;;) {} }

#include "engine/engine_collision_sdf.h"
#include "engine/engine_inverse.h"
#include "engine/engine_plugin.h"
#include "engine/engine_ray.h"
#include "thread/thread_pool.h"
#include "thread/thread_task.h"

// sensors (rangefinder, geom distance, SDF): the model has no sensors
D54_UNAVAILABLE(mjtNum, mj_ray, (const mjModel* m, const mjData* d, const mjtNum* pnt,
                const mjtNum* vec, const mjtByte* geomgroup, mjtByte flg_static, int bodyexclude,
                int geomid[1]))
D54_UNAVAILABLE(const mjpPlugin*, mjc_getSDF, (const mjModel* m, int id))
D54_UNAVAILABLE(mjtNum, mjc_distance, (const mjModel* m, const mjData* d, const mjSDF* s,
                const mjtNum x[3]))
// mjENBL_FWDINV is never set
D54_UNAVAILABLE(void, mj_compareFwdInv, (const mjModel* m, mjData* d))
// plugins: the model has none (nplugin == 0); no plugin registry is compiled
D54_UNAVAILABLE(int, mjp_pluginCount, (void))
D54_UNAVAILABLE(const mjpPlugin*, mjp_getPluginAtSlot, (int slot))
D54_UNAVAILABLE(const mjpPlugin*, mjp_getPluginAtSlotUnsafe, (int slot, int nslot))
// thread pool: never bound (d->threadpool == NULL); no thread pool is compiled
D54_UNAVAILABLE(void, mju_defaultTask, (mjTask* task))
D54_UNAVAILABLE(void, mju_taskJoin, (mjTask* task))
D54_UNAVAILABLE(void, mju_threadPoolEnqueue, (mjThreadPool* thread_pool, mjTask* task))
D54_UNAVAILABLE(size_t, mju_threadPoolCurrentWorkerId, (mjThreadPool* thread_pool))
D54_UNAVAILABLE(mjStackInfo*, mju_getStackInfoForThread, (mjData* d, size_t thread_id))
D54_UNAVAILABLE(void, mju_threadPoolLockAllocMutex, (mjThreadPool* thread_pool))
D54_UNAVAILABLE(void, mju_threadPoolUnlockAllocMutex, (mjThreadPool* thread_pool))
D54_UNAVAILABLE(mjtNum, mju_rayGeom, (const mjtNum* pos, const mjtNum* mat, const mjtNum* size,
                const mjtNum* pnt, const mjtNum* vec, int geomtype))
