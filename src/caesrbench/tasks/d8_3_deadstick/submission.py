"""Version-specific fixed-action submission authority."""
from . import interface
from caesrbench.tasks.c3_common.d8_submission import Submission
_service=Submission(interface)
PROFILE=interface.PROFILE
SPEC=interface.SPEC
World=interface.World
MAX_ROWS=interface.FINAL_MAX_TICKS
validate=_service.validate
freeze=_service.freeze
replay=_service.replay
replay_directory=_service.replay_directory
