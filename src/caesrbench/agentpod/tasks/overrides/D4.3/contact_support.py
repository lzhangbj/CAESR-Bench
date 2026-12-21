"""Public contact configuration only; no cloth constitutive model or reset."""

CONTACT = dict(
    radius_m=0.001,
    activation_gap_m=0.0017,
    friction=0.2,
    friction_velocity_m_s=0.017,
    requested_default_stiffness=40000000.0,
    ground_z_m=-1.0,
)


def configure_scene_config(config):
    config["contact"]["d_hat"] = CONTACT["activation_gap_m"]
    config["contact"]["d_hat_relative"] = 0.0
    config["contact"]["eps_velocity"] = CONTACT["friction_velocity_m_s"]
    config["contact"]["eps_velocity_relative"] = 0.0
    return config


def configure_scene(scene):
    """Call before world initialization, with the frozen native implementation."""
    from uipc.geometry import ground

    scene.contact_tabular().default_model(
        CONTACT["friction"], CONTACT["requested_default_stiffness"]
    )
    scene.objects().create("known support ground").geometries().create(
        ground(CONTACT["ground_z_m"])
    )


def enable_surface_contact(scene, mesh):
    """Mesh must already have its chosen constitution and contact radius attached.

    The agent supplies its own material model. CONTACT['radius_m'] is the radius
    used by the contact tool; the native library reads a mesh's contact radius
    from its per-vertex `thickness` attribute, which constitutions set from their
    `thickness` argument. Native may clamp/adapt contact stiffness;
    inspect its diagnostics instead of interpreting the request as a fixed force.
    """
    from uipc.geometry import label_surface

    label_surface(mesh)
    scene.contact_tabular().default_element().apply_to(mesh)
