#pragma once
// Private prototype ABI v1. POD data; no Python call inside solver iterations.
struct D55Query {
 int operation;
 double volume, kernel, pressure, mass, density, density0, viscosity, dimension, h2;
 double center[3];
 double xi[3], xj[3], vi[3], vj[3], gradient[3], acceleration[3];
 int apply_reaction;
};
struct D55Result { double scalar; double vector[3]; double reaction[3]; double torque[3]; };
using D55FluidFunction = void (*)(const D55Query*,D55Result*);
bool d55_is_free(unsigned boundary_index);
D55Result d55_fluid(const D55Query& query);
void d55_transfer();
struct D55ContactQuery {
 int phase;
 double inv_mass[2],position[6],velocity[6],inertia_inverse_world[18],omega[6];
 double cp0[3],cp1[3],normal[3],restitution,stiffness,friction,sum_impulses,cache[15];
};
struct D55ContactResult { int accepted; double sum_impulses,cache[15],delta_velocity[6],delta_omega[6]; };
using D55ContactFunction = void (*)(const D55ContactQuery*,D55ContactResult*);
D55ContactResult d55_contact(const D55ContactQuery&);
