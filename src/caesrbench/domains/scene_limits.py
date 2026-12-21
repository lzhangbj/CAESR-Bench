"""Approved D1.1 development limits; worst-case runtime qualification pending.

Artifact limits are independent from working-directory/cache resource limits.
Keep this generic module in the public SDK, builder and independent validator.
"""
PROFILE='d1.1-blend-v4-development'
PACKAGE_BYTES=512*1024*1024
# Internal captures may expand up to the existing preparation workspace; this
# is not an additional submission quota or a memory/time allowance increase.
CAPTURE_BYTES=16*1024**3
PACKAGE_FILES=None
MANIFEST_BYTES=PACKAGE_BYTES
PATH_BYTES=4096
PATH_COMPONENT_BYTES=255
PATH_COMPONENTS=64
CAMERA_JSON_BYTES=PACKAGE_BYTES
VERTICES=None
TRIANGLES=None
TEXTURE_SIDE=None
TEXTURE_PIXELS=None
