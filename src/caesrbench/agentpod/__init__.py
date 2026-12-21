"""Agent-in-Pod harness."""
import sys

# Host-side code of this package imports checkers out of task packages and other read-only
# material trees. Never let Python write ``__pycache__`` next to them (incidents 2026-11-11).
sys.dont_write_bytecode = True
