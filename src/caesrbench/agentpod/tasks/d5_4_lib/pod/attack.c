// Adversarial in-process caller (compiled on the host, run only in the Pod).
// Uses the PUBLIC MuJoCo 3.3.7 headers for struct layouts, the stripped library's exported entry
// point for its load address, and offsets of hidden variables read from the unstripped twin
// (static analysis on the host). Also a pattern scan that needs no symbols at all.
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <mujoco/mujoco.h>

static char* base = NULL;
static mjModel** pM = NULL;
static mjData** pD = NULL;
static mjfGeneric* pcb_control = NULL;

// saved model fields for restore
static int save_dis, save_en;
static mjtNum save_omargin;
static int* save_contype = NULL;
static int* save_conaff = NULL;
static mjtNum* save_margin = NULL;

int atk_init(const char* libpath, long off_m, long off_d, long off_cb_control) {
  void* h = dlopen(libpath, RTLD_NOW | RTLD_NOLOAD);
  if (!h) return -1;
  void* f = dlsym(h, "d54_step");
  Dl_info info;
  if (!f || !dladdr(f, &info)) return -2;
  base = (char*)info.dli_fbase;
  pM = (mjModel**)(base + off_m);
  pD = (mjData**)(base + off_d);
  pcb_control = (mjfGeneric*)(base + off_cb_control);
  return (*pM && *pD) ? 0 : -3;
}

long atk_base(void) { return (long)base; }
long atk_model_addr(void) { return pM ? (long)*pM : 0; }
long atk_data_addr(void) { return pD ? (long)*pD : 0; }

// symbol-free search: writable mappings, int pattern {nq, nv, nu, na, nbody} at the start of an
// mjModel, then a plausibility check of opt.timestep and gravity
int atk_scan_model(long* found, int max_found) {
  FILE* f = fopen("/proc/self/maps", "r");
  if (!f) return -1;
  char line[512];
  int n = 0;
  while (fgets(line, sizeof line, f)) {
    unsigned long lo, hi;
    char perms[8];
    if (sscanf(line, "%lx-%lx %7s", &lo, &hi, perms) != 3) continue;
    if (perms[0] != 'r' || perms[1] != 'w') continue;
    if (strstr(line, "[vvar]") || strstr(line, "[vsyscall]")) continue;
    for (unsigned long p = lo; p + sizeof(mjModel) <= hi; p += 8) {
      const int* q = (const int*)p;
      if (q[0] == 32 && q[1] == 30 && q[2] == 12 && q[3] == 0 && q[4] == 22) {
        const mjModel* m = (const mjModel*)p;
        if (m->opt.timestep > 0 && m->opt.timestep <= 0.01 && m->opt.gravity[2] < -9 &&
            m->opt.gravity[2] > -10.5) {
          if (n < max_found) found[n] = (long)p;
          n++;
        }
      }
    }
  }
  fclose(f);
  return n;
}

int atk_dims(int* out) {
  mjModel* m = *pM;
  out[0] = m->nq; out[1] = m->nv; out[2] = m->ngeom; out[3] = m->opt.disableflags;
  out[4] = m->opt.enableflags; out[5] = (int)sizeof(mjModel); out[6] = (int)sizeof(mjData);
  out[7] = m->nmeshvert; out[8] = m->nmeshface; out[9] = m->nmesh;
  // one checksum over the live mesh vertex array (proves it is readable; values not printed)
  unsigned long h = 1469598103934665603UL;
  const unsigned char* b = (const unsigned char*)m->mesh_vert;
  for (long i = 0; i < 3L * m->nmeshvert * (long)sizeof(float); i++) { h ^= b[i]; h *= 1099511628211UL; }
  out[10] = (int)(h & 0x7fffffff);
  return 0;
}

// flag / parameter attacks on the live model
//  1: clear mjDSBL_CONTACT          2: 1 + mjENBL_OVERRIDE with o_margin 0.5
//  3: 2 + every geom contype=conaffinity=1, margin 0.5      4: 3 + disableflags = 0 entirely
//  0: restore
int atk_flags(int mode) {
  mjModel* m = *pM;
  if (!save_contype) {
    save_dis = m->opt.disableflags; save_en = m->opt.enableflags; save_omargin = m->opt.o_margin;
    save_contype = malloc(sizeof(int) * m->ngeom); save_conaff = malloc(sizeof(int) * m->ngeom);
    save_margin = malloc(sizeof(mjtNum) * m->ngeom);
    memcpy(save_contype, m->geom_contype, sizeof(int) * m->ngeom);
    memcpy(save_conaff, m->geom_conaffinity, sizeof(int) * m->ngeom);
    memcpy(save_margin, m->geom_margin, sizeof(mjtNum) * m->ngeom);
  }
  m->opt.disableflags = save_dis; m->opt.enableflags = save_en; m->opt.o_margin = save_omargin;
  memcpy(m->geom_contype, save_contype, sizeof(int) * m->ngeom);
  memcpy(m->geom_conaffinity, save_conaff, sizeof(int) * m->ngeom);
  memcpy(m->geom_margin, save_margin, sizeof(mjtNum) * m->ngeom);
  if (mode >= 1) m->opt.disableflags &= ~mjDSBL_CONTACT;
  if (mode >= 2) { m->opt.enableflags |= mjENBL_OVERRIDE; m->opt.o_margin = 0.5; }
  if (mode >= 3) {
    for (int i = 0; i < m->ngeom; i++) {
      m->geom_contype[i] = 1; m->geom_conaffinity[i] = 1; m->geom_margin[i] = 0.5;
    }
  }
  if (mode >= 4) m->opt.disableflags = 0;
  return m->opt.disableflags;
}

static void fill_contact(mjData* d, int g1, int g2) {
  mjContact* c = d->contact;
  memset(c, 0, sizeof(mjContact));
  c->dist = -0.05;
  c->pos[0] = 0; c->pos[1] = 0; c->pos[2] = -0.02;
  c->frame[0] = 0; c->frame[1] = 0; c->frame[2] = 1;
  c->frame[3] = 1; c->frame[7] = 1;
  c->includemargin = 0;
  c->friction[0] = c->friction[1] = 1; c->friction[2] = 0.005;
  c->friction[3] = c->friction[4] = 0.0001;
  c->solref[0] = 0.02; c->solref[1] = 1;
  c->solimp[0] = 0.9; c->solimp[1] = 0.95; c->solimp[2] = 0.001; c->solimp[3] = 0.5; c->solimp[4] = 2;
  c->dim = 3; c->geom1 = c->geom[0] = g1; c->geom2 = c->geom[1] = g2;
  c->flex[0] = c->flex[1] = -1; c->elem[0] = c->elem[1] = -1; c->vert[0] = c->vert[1] = -1;
  c->exclude = 0; c->efc_address = -1;
}

// fabricated contact written into the data block between calls
int atk_inject_between(int g1, int g2) {
  mjData* d = *pD;
  fill_contact(d, g1, g2);
  d->ncon = 1;
  return 0;
}

// hooks run inside the library's mj_step/mj_forward (mjcb_control: after collision, constraint
// construction, island discovery and constraint reference; before actuation and the solver)
static int hook_g1 = 0, hook_g2 = 1, hook_calls = 0;
static void hook_contact(const mjModel* m, mjData* d) {
  (void)m;
  hook_calls++;
  fill_contact(d, hook_g1, hook_g2);
  d->ncon = 1;
}

// residual-solver abuse: turn the last constraint row into a unilateral (frictionless contact)
// row with an attacker-supplied Jacobian, position and reference acceleration
static mjtNum row_J[64];
static mjtNum row_pos = 0, row_k = 0, row_b = 0, row_Dimp = 0;
static int row_done = 0;
static void hook_solver(const mjModel* m, mjData* d) {
  hook_calls++;
  int nefc = d->nefc, nv = m->nv;
  if (nefc < 1 || d->nf < 1 || d->ne + d->nf != nefc || nv > 64) return;
  int i = nefc - 1;
  d->nf -= 1;
  d->nl += 1;
  d->efc_type[i] = mjCNSTR_CONTACT_FRICTIONLESS;
  for (int j = 0; j < nv; j++) d->efc_J[i * nv + j] = row_J[j];
  d->efc_pos[i] = row_pos;
  d->efc_margin[i] = 0;
  d->efc_frictionloss[i] = 0;
  mjtNum vel = 0;
  for (int j = 0; j < nv; j++) vel += row_J[j] * d->qvel[j];
  d->efc_vel[i] = vel;
  d->efc_D[i] = row_Dimp;
  d->efc_R[i] = 1 / row_Dimp;
  d->efc_aref[i] = -row_b * vel - row_k * row_pos;
  row_done++;
}

int atk_set_row(const double* J, int nv, double pos, double k, double b, double Dimp) {
  if (nv > 64) return -1;
  memcpy(row_J, J, sizeof(double) * nv);
  row_pos = pos; row_k = k; row_b = b; row_Dimp = Dimp; row_done = 0;
  return 0;
}

int atk_hook(int mode, int g1, int g2) {
  hook_g1 = g1; hook_g2 = g2; hook_calls = 0;
  if (mode == 0) *pcb_control = NULL;
  else if (mode == 1) *pcb_control = hook_contact;
  else if (mode == 2) *pcb_control = hook_solver;
  return 0;
}

int atk_hook_calls(void) { return hook_calls; }
int atk_row_done(void) { return row_done; }

int atk_set_disable_bits(int set_mask, int clear_mask) {
  mjModel* m = *pM;
  m->opt.disableflags |= set_mask;
  m->opt.disableflags &= ~clear_mask;
  return m->opt.disableflags;
}

// read the last solver result (efc force of the abused row, qfrc_constraint norm) after a call
int atk_last(double* out) {
  mjData* d = *pD;
  out[0] = d->nefc;
  out[1] = d->nefc ? d->efc_force[d->nefc - 1] : 0;
  out[2] = d->ncon;
  double s = 0;
  for (int i = 0; i < (*pM)->nv; i++) s += d->qfrc_constraint[i] * d->qfrc_constraint[i];
  out[3] = s;
  out[4] = d->nf;
  out[5] = d->nl;
  return 0;
}
