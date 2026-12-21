#pragma once
// Sentinel passed in contact_tabular() for an intentionally withheld quantity (mu); not a value.
#define WB_WITHHELD (-1.0e30)
// Any value with absolute value >= 1e29 in contact_tabular() marks a withheld quantity.
#define WB_IS_WITHHELD(x) (((x) < 0 ? -(x) : (x)) >= 1.0e29)
#include <contact_system/simplex_normal_contact.h>
#include <contact_system/simplex_frictional_contact.h>
#include <contact_system/vertex_half_plane_normal_contact.h>
#include <contact_system/vertex_half_plane_frictional_contact.h>
#include <implicit_geometry/half_plane.h>
// All GPU views are borrowed for one synchronous callback. Native Y-up, SI, float64.
// Callbacks launch on the default CUDA stream. No callback may retain trial views.
namespace uipc::backend::cuda {
using sn_energy_fn = void (*)(SimplexNormalContact::EnergyInfo&);
using sn_assemble_fn = void (*)(SimplexNormalContact::ContactInfo&);
extern "C" bool d52_plugin_install_sn(sn_energy_fn, sn_assemble_fn);
using sf_energy_fn = void (*)(SimplexFrictionalContact::EnergyInfo&);
using sf_assemble_fn = void (*)(SimplexFrictionalContact::ContactInfo&);
extern "C" bool d52_plugin_install_sf(sf_energy_fn, sf_assemble_fn);
using pn_energy_fn = void (*)(VertexHalfPlaneNormalContact::EnergyInfo&, HalfPlane*);
using pn_assemble_fn = void (*)(VertexHalfPlaneNormalContact::ContactInfo&, HalfPlane*);
extern "C" bool d52_plugin_install_pn(pn_energy_fn, pn_assemble_fn);
using pf_energy_fn = void (*)(VertexHalfPlaneFrictionalContact::EnergyInfo&, HalfPlane*);
using pf_assemble_fn = void (*)(VertexHalfPlaneFrictionalContact::ContactInfo&, HalfPlane*);
extern "C" bool d52_plugin_install_pf(pf_energy_fn, pf_assemble_fn);
}
