"""Authoritative artifact limits shared by validators and public metadata.

D8.1 uses bounded streaming tokens and action count, with no fixed action-file
byte quota. D9's tree limits remain independent from D8 action-file limits.
"""
from dataclasses import asdict, dataclass

METADATA_BYTES = 65536
ACTION_BYTES = 16 * 1024**2
POLICY_BYTES = 1024**3
POLICY_FILE_BYTES = 256 * 1024**2
POLICY_ENTRIES = 20000


@dataclass(frozen=True)
class SubmissionLimits:
    kind: str | None
    action_file_bytes: int | None = None
    metadata_bytes: int | None = None
    summary_bytes: int | None = None
    tree_bytes: int | None = None
    file_bytes: int | None = None
    entries: int | None = None

    def public(self):
        values = asdict(self)
        values['null_semantics'] = {
            key: ('unbounded' if self.kind == 'action_sequence' and key == 'action_file_bytes'
                  else 'not_applicable')
            for key, value in values.items() if value is None
        }
        return values


def for_task(task_id):
    if task_id not in {f'D{family}.{n}' for family in (7, 8, 9) for n in range(1, 6)}:
        raise ValueError('Unknown C3 task: ' + str(task_id))
    if task_id.startswith('D7'):return SubmissionLimits(None)
    if task_id.startswith('D8'):
        return SubmissionLimits('action_sequence',None if task_id=='D8.1' else ACTION_BYTES,
                                METADATA_BYTES,METADATA_BYTES)
    return SubmissionLimits('policy_program',tree_bytes=POLICY_BYTES,
                            file_bytes=POLICY_FILE_BYTES,entries=POLICY_ENTRIES)
