#pragma once
#include <cmath>
// Withheld interaction coefficients (friction, restitution, contact stiffness): in the contact query a
// value with absolute value >= 1e29 is not a physical value; it marks that the quantity is withheld.
// Actual query values: friction = -1.0e30 (sum of the two bodies' -5e29), restitution = +1.0e30
// (product of the two bodies' 1e15), stiffness = -1.0e30.
#define WB_WITHHELD (-1.0e30)
#define WB_IS_WITHHELD(x) (std::fabs(x) >= 1.0e29)
struct D55ContactQuery {
 int phase;
 double inv_mass[2],position[6],velocity[6],inertia_inverse_world[18],omega[6];
 double cp0[3],cp1[3],normal[3],restitution,stiffness,friction,sum_impulses,cache[15];
};
struct D55ContactResult { int accepted; double sum_impulses,cache[15],delta_velocity[6],delta_omega[6]; };
using D55ContactFunction = void (*)(const D55ContactQuery*,D55ContactResult*);
