"""Reduced pneumatic contact: explicit gas volume and carcass energy.

This is an idealized tire, NOT a calibrated commercial tire or FEA simulation.
The tread crown is a local elliptic paraboloid with longitudinal radius R and
transverse radius C. Flattening by d displaces Vloss = pi*sqrt(R*C)*d**2.0
Thus patch area A=d(Vloss)/dd=2*pi*sqrt(R*C)*d. A sealed ideal gas obeys
p_abs*V**gamma=constant. The normal elastic force is gauge_pressure*A plus
the derivative of a fixed carcass strain energy. This energy construction
distinguishes pressure from an arbitrary contact-stiffness label.

Valid only for d <= 0.07 m (moderate deflection, no sidewall folding). Rollouts
outside this domain are rejected, not silently clamped. The gauge pressure input
is the cold, unloaded value; instantaneous pressure is a derived local state.
"""
import math

RADIUS = 0.37
CROWN_RADIUS = 0.09
WIDTH = 0.27
VOLUME = 0.045
ATMOSPHERE = 101325.0
GAMMA = 1.4
CAP = math.pi * math.sqrt(RADIUS * CROWN_RADIUS)
CARCASS_K = 22000.0
CARCASS_K3 = 8000000.0
CONTACT_DAMPING = 220.0
MAX_DEFLECTION = 0.07


def contact_geometry(deflection):
    d = max(float(deflection), 0.0)
    if d > MAX_DEFLECTION:
        raise ValueError(f'tire deflection {d} exceeds validated model domain')
    return 2*CAP*d, VOLUME-CAP*d*d


def elastic_force(deflection, cold_pressure_pa):
    if cold_pressure_pa <= 0:
        raise ValueError('cold gauge pressure must be positive')
    d = max(float(deflection), 0.0)
    area, volume = contact_geometry(d)
    pressure = (cold_pressure_pa+ATMOSPHERE)*(VOLUME/volume)**GAMMA-ATMOSPHERE
    return pressure*area + CARCASS_K*d + CARCASS_K3*d**3


def stored_energy(deflection, cold_pressure_pa):
    d = max(float(deflection), 0.0)
    _, volume = contact_geometry(d)
    p0 = cold_pressure_pa+ATMOSPHERE
    gas = p0*VOLUME/(GAMMA-1)*((VOLUME/volume)**(GAMMA-1)-1)
    atmospheric_work = ATMOSPHERE*(VOLUME-volume)
    return gas-atmospheric_work + 0.5*CARCASS_K*d*d + 0.25*CARCASS_K3*d**4


def normal_force(deflection, compression_speed, cold_pressure_pa):
    elastic = elastic_force(deflection, cold_pressure_pa)
    if deflection <= 0:
        return 0.0
    # No adhesive contact; truncation retains dissipation on unloading.
    return max(0.0, elastic+CONTACT_DAMPING*compression_speed)
