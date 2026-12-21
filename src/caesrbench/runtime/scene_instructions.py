"""Shared development-quality guidance; no task-specific metric disclosure."""

QUALITY_GUIDANCE = '''A structurally valid submission is a prerequisite, not the completion criterion.
Save and validate a minimal candidate early, then improve all required aspects
using the public evidence and permitted tools. Preserve your best valid candidate.
Continue while further work reasonably promises meaningful improvement and enough
time remains to finalize safely. You may submit early if further work is unlikely
to yield meaningful improvement; explain that judgment and remaining limitations
in summary.md. Reserve time for validation, packaging and explicit submission.
Saving, packaging, validation and checkpoints alone do not submit. Submit before
the controller deadline; acceptance freezes the submitted bytes.'''


def with_quality_guidance(text):
    if QUALITY_GUIDANCE in text:
        return text
    return text.rstrip() + '\n\n' + QUALITY_GUIDANCE + '\n'
