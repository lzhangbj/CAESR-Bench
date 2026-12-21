# caesrbench reminder hook. Use as BASH_ENV or source it from a shell profile.
# When the controller has created $CAESRBENCH_CONTROL_DIR/remind and nobody has
# shown the reminder yet, print one line to stderr and create remind.shown
# (hard link of a private temp file: atomic, so exactly one shell prints it).
# The line is the first line of the remind file when it is not empty (the
# controller writes the text there, e.g. for a task without submission),
# otherwise the default line below.
# Otherwise it only runs two builtin tests. It never fails the calling command,
# also under `set -eu`, and leaves no variables behind.
# A CLI's start-up snapshot shell (Claude Code, Codex: `bash -c` capturing the
# environment) never consumes the reminder: nobody would see it.
case "${BASH_EXECUTION_STRING:-}" in
  *SNAPSHOT_FILE=*|*'# Snapshot file'*) ;;
  *)
if [ -e "${CAESRBENCH_CONTROL_DIR:-/work/.caesrbench}/remind" ] \
   && [ ! -e "${CAESRBENCH_CONTROL_DIR:-/work/.caesrbench}/remind.shown" ]; then
  __wb_d="${CAESRBENCH_CONTROL_DIR:-/work/.caesrbench}"
  __wb_t="$__wb_d/.remind.shown.$$"
  if (date -u +%Y-%m-%dT%H:%M:%SZ > "$__wb_t") 2>/dev/null \
     && ln "$__wb_t" "$__wb_d/remind.shown" 2>/dev/null; then
    __wb_m=
    if IFS= read -r __wb_m 2>/dev/null <"$__wb_d/remind"; then :; fi
    printf '%s\n' "${__wb_m:-About 10 minutes remain. Make sure you have submitted at least once with caesrbench-submit before the deadline.}" >&2 2>/dev/null || :
  fi
  rm -f "$__wb_t" 2>/dev/null || :
  unset __wb_d __wb_t __wb_m || :
fi
  ;;
esac
:
