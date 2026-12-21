// d54support: contact-free D5.4 component library (feasibility build).
//
// Mirrors caesrbench/tasks/d5_4_towing/kernel.py (sha256 bcb91c71...) call for call:
//   _state: mj_resetData, assign qpos/qvel/qacc_warmstart, time
//   step:   dt check, m->opt.timestep=dt (persists, as in the kernel), ctrl, range check,
//           qfrc_applied, mj_step, ncon check, warning check
//   geometry: mj_kinematics, mj_comPos
//   point_jacobian: body check, point check, mj_kinematics, mj_comPos, mj_jac
//   smooth_dynamics: ctrl, mj_forward, mj_fullM
// Shape checks and the quaternion-norm check stay in the Python wrapper (numpy, as in the
// kernel); this file re-checks finiteness and every range condition.
// The model is embedded (d54_model_blob) and loaded from memory; contacts are disabled with
// the same flag as the kernel, and the collision pipeline is not compiled at all (stubs.c).

#include <math.h>
#include <setjmp.h>
#include <stdatomic.h>
#include <stdlib.h>
#include <string.h>

#include <mujoco/mujoco.h>
#include "engine/engine_io.h"

#define D54_EXPORT __attribute__((visibility("default")))

enum {
  D54_OK = 0,
  D54_EBUSY = 1,       // concurrent call
  D54_EINIT = 2,       // embedded model failed to load
  D54_ESTATE = 3,      // qpos/qvel/qacc_warmstart not finite
  D54_ETIME = 4,       // invalid time
  D54_EDT = 5,         // invalid timestep
  D54_EVECTOR = 6,     // torque/interaction_force/point not finite or missing
  D54_ETORQUE = 7,     // torque outside limits
  D54_EBODY = 8,       // invalid body
  D54_ECONTACT = 9,    // contact boundary violated (ncon != 0)
  D54_EWARNING = 10,   // component dynamics warning
  D54_EENGINE = 11,    // engine error (mju_error)
};

extern const unsigned char d54_model_blob[];
extern const unsigned char d54_model_blob_end[];

static mjModel* M = NULL;
static mjData* D = NULL;
static int init_state = 0;  // 0: not tried, 1: ok, -1: failed
static int site_dog = -1, site_cart = -1;
static jmp_buf JB;
static int in_call = 0;
static atomic_flag BUSY = ATOMIC_FLAG_INIT;

static void on_error(const char* msg) {
  (void)msg;
  if (in_call) {
    longjmp(JB, 1);
  }
  abort();
}

static void on_warning(const char* msg) {
  (void)msg;  // text warnings are silent; data warnings are counted in d->warning
}

static int all_finite(const double* x, int n) {
  for (int i = 0; i < n; i++) {
    if (!isfinite(x[i])) {
      return 0;
    }
  }
  return 1;
}

// called inside the setjmp scope
static int init_once(void) {
  if (init_state) {
    return init_state > 0 ? D54_OK : D54_EINIT;
  }
  init_state = -1;
  mju_user_error = on_error;
  mju_user_warning = on_warning;
  long n = (long)(d54_model_blob_end - d54_model_blob);
  M = mj_loadModelBuffer(d54_model_blob, (int)n);
  if (!M) {
    return D54_EINIT;
  }
  M->opt.disableflags |= mjDSBL_CONTACT;
  D = mj_makeData(M);
  if (!D) {
    return D54_EINIT;
  }
#if defined(D54_SITE_DOG) && defined(D54_SITE_CART)
  // names are zeroed in the embedded model: hitch site ids resolved at build time
  site_dog = D54_SITE_DOG;
  site_cart = D54_SITE_CART;
#else
  site_dog = mj_name2id(M, mjOBJ_SITE, "dog_hitch");
  site_cart = mj_name2id(M, mjOBJ_SITE, "cart_hitch");
#endif
  if (site_dog < 0 || site_cart < 0 || site_dog >= M->nsite || site_cart >= M->nsite ||
      M->nq != 32 || M->nv != 30 || M->nu != 12) {
    return D54_EINIT;
  }
  init_state = 1;
  return D54_OK;
}

static int set_state(const double* qpos, const double* qvel, const double* qacc_ws, double time) {
  if (!qpos || !qvel || !qacc_ws || !all_finite(qpos, M->nq) || !all_finite(qvel, M->nv) ||
      !all_finite(qacc_ws, M->nv)) {
    return D54_ESTATE;
  }
  if (!isfinite(time)) {
    return D54_ETIME;
  }
  mj_resetData(M, D);
  memcpy(D->qpos, qpos, sizeof(double) * M->nq);
  memcpy(D->qvel, qvel, sizeof(double) * M->nv);
  memcpy(D->qacc_warmstart, qacc_ws, sizeof(double) * M->nv);
  D->time = time;
  return D54_OK;
}

#define BEGIN_CALL                                   \
  if (atomic_flag_test_and_set(&BUSY)) {             \
    return D54_EBUSY;                                \
  }                                                  \
  volatile int rc = D54_OK;                          \
  if (setjmp(JB)) {                                  \
    in_call = 0;                                     \
    rc = D54_EENGINE;                                \
    goto done;                                       \
  }                                                  \
  in_call = 1;                                       \
  rc = init_once();                                  \
  if (rc) goto done;

#define END_CALL                                     \
  done:                                              \
  in_call = 0;                                       \
  atomic_flag_clear(&BUSY);                          \
  return rc;

// dims[0..5] = nq, nv, nu, nbody, ngeom, abi version
D54_EXPORT int d54_info(int* dims, int ndims) {
  BEGIN_CALL
  if (!dims || ndims < 6) {
    rc = D54_EVECTOR;
    goto done;
  }
  dims[0] = M->nq; dims[1] = M->nv; dims[2] = M->nu;
  dims[3] = M->nbody; dims[4] = M->ngeom; dims[5] = 1;
  END_CALL
}

D54_EXPORT int d54_geometry(const double* qpos, const double* qvel, const double* qacc_ws,
                            double time, double* body_xpos, double* body_xmat,
                            double* geom_xpos, double* geom_xmat, double* hitches) {
  BEGIN_CALL
  rc = set_state(qpos, qvel, qacc_ws, time);
  if (rc) goto done;
  mj_kinematics(M, D);
  mj_comPos(M, D);
  memcpy(body_xpos, D->xpos, sizeof(double) * 3 * M->nbody);
  memcpy(body_xmat, D->xmat, sizeof(double) * 9 * M->nbody);
  memcpy(geom_xpos, D->geom_xpos, sizeof(double) * 3 * M->ngeom);
  memcpy(geom_xmat, D->geom_xmat, sizeof(double) * 9 * M->ngeom);
  memcpy(hitches, D->site_xpos + 3 * site_dog, sizeof(double) * 3);
  memcpy(hitches + 3, D->site_xpos + 3 * site_cart, sizeof(double) * 3);
  END_CALL
}

D54_EXPORT int d54_point_jacobian(const double* qpos, const double* qvel, const double* qacc_ws,
                                  double time, int body_id, const double* point,
                                  double* jacp, double* jacr) {
  BEGIN_CALL
  rc = set_state(qpos, qvel, qacc_ws, time);
  if (rc) goto done;
  if (body_id < 0 || body_id >= M->nbody) {
    rc = D54_EBODY;
    goto done;
  }
  if (!point || !all_finite(point, 3)) {
    rc = D54_EVECTOR;
    goto done;
  }
  double p[3] = {point[0], point[1], point[2]};
  mj_kinematics(M, D);
  mj_comPos(M, D);
  mju_zero(jacp, 3 * M->nv);
  mju_zero(jacr, 3 * M->nv);
  mj_jac(M, D, jacp, jacr, p, body_id);
  END_CALL
}

D54_EXPORT int d54_smooth_dynamics(const double* qpos, const double* qvel, const double* qacc_ws,
                                   double time, const double* torque, double* mass,
                                   double* bias, double* passive, double* actuator) {
  BEGIN_CALL
  rc = set_state(qpos, qvel, qacc_ws, time);
  if (rc) goto done;
  if (!torque || !all_finite(torque, M->nu)) {
    rc = D54_EVECTOR;
    goto done;
  }
  memcpy(D->ctrl, torque, sizeof(double) * M->nu);
  mj_forward(M, D);
  mj_fullM(M, mass, D->qM);
  memcpy(bias, D->qfrc_bias, sizeof(double) * M->nv);
  memcpy(passive, D->qfrc_passive, sizeof(double) * M->nv);
  memcpy(actuator, D->qfrc_actuator, sizeof(double) * M->nv);
  END_CALL
}

// torque == NULL / force == NULL: the caller's vector failed conversion; the kernel raises at
// that point, after the timestep (and, for force, ctrl) assignment, so this does the same.
D54_EXPORT int d54_step(const double* qpos, const double* qvel, const double* qacc_ws,
                        double time, const double* torque, const double* force, double dt,
                        double* time_out, double* qpos_out, double* qvel_out,
                        double* qacc_ws_out) {
  BEGIN_CALL
  rc = set_state(qpos, qvel, qacc_ws, time);
  if (rc) goto done;
  if (!isfinite(dt) || !(1e-5 <= dt && dt <= .01)) {
    rc = D54_EDT;
    goto done;
  }
  M->opt.timestep = dt;
  if (!torque || !all_finite(torque, M->nu)) {
    rc = D54_EVECTOR;
    goto done;
  }
  memcpy(D->ctrl, torque, sizeof(double) * M->nu);
  for (int i = 0; i < M->nu; i++) {
    if (D->ctrl[i] < M->actuator_ctrlrange[2 * i] || D->ctrl[i] > M->actuator_ctrlrange[2 * i + 1]) {
      rc = D54_ETORQUE;
      goto done;
    }
  }
  if (!force || !all_finite(force, M->nv)) {
    rc = D54_EVECTOR;
    goto done;
  }
  memcpy(D->qfrc_applied, force, sizeof(double) * M->nv);
  mj_step(M, D);
  if (D->ncon) {
    rc = D54_ECONTACT;
    goto done;
  }
  for (int i = 0; i < mjNWARNING; i++) {
    if (D->warning[i].number) {
      rc = D54_EWARNING;
      goto done;
    }
  }
  *time_out = D->time;
  memcpy(qpos_out, D->qpos, sizeof(double) * M->nq);
  memcpy(qvel_out, D->qvel, sizeof(double) * M->nv);
  memcpy(qacc_ws_out, D->qacc_warmstart, sizeof(double) * M->nv);
  END_CALL
}
