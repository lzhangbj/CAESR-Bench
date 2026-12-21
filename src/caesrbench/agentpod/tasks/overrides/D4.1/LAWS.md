# D4.1 — physical-information boundary

The following defines the supplied physical information.
The agent receives geometry, clamp, rest/zero initialization, physical control
units and force application semantics. Constitutive response, physical properties and internal discretization
are learned or approximated from
visual experiments. No material family name, equation table, target force code,
private mesh or coefficient JSON is included in the new public package.

Force is a supplied total vector in world coordinates, spatially distributed on
a declared material patch. The package specifies exact center/radius, Gaussian
reference-volume normalization and knot interpolation; these are control meaning,
not a hidden material answer. The clamp is explicit.
For material reference position X, center c and radius r, the spatial weight is
w(X) = exp(−0.5 × ‖X−c‖² / r²). Thus radius is the Gaussian standard deviation,
not a hard cutoff. Normalize w by its integral over reference material volume;
the force density is w(X) / ∫w dV × F(t). Each load is normalized separately and
loads add. Force vectors are linearly interpolated between their supplied knots,
and evaluated at the end of each integration step. Discretization/quadrature is
an agent choice; this definition specifies the applied control, not a material law.

The accepted regime contains no self/external collision; do not add unknown wind,
gravity, prestress or physical memory to explain undocumented effects.

The reference simulator's numerical settings are not given. The following quantities are intentionally withheld: the reference simulator's time integrator, its internal step size, its solver tolerances (relative and absolute), its iteration and line-search limits and its solver history length (every entry of numerical.json; reference_integrator and reference_dt_s in evaluation.json; secondary_integrator in scene.json). Where they would appear in the files, the string "<withheld>" stands in their place. It is not a physical value; it only marks that the quantity is hidden. Choose your own numerical method and settings and reproduce the demonstrated response at the required output times. Using a placeholder as if it were a value is an error. The optional generic solver support (`sdk.serve` and `generic_solver.py`) is a tool, not a description of the reference simulator: it runs with its own default step and solver settings, which `sdk.serve` reads from `numerical_support.json`; you may change them or use another solver.
The agent may choose a different
representation producing equivalent responses. Only future response is scored.
