"""D4-owned legacy corpus and public-observation policies."""
from caesrbench.tasks.c2_common.cases import CasePolicy


def corpus_policy(task_id, version):
    from caesrbench.tasks.c2_common.corpus import CorpusPolicy, VERSION
    if task_id not in ('D4.1', 'D4.2', 'D4.3', 'D4.4', 'D4.5') or version != VERSION:
        raise ValueError('Unsupported D4 corpus version')
    return CorpusPolicy()


def pneumatic_audit(public):
    from caesrbench.tasks.d4_2_pneumatic.cluster_policy import audit_public
    return audit_public(public)


def policy(task_id, execution_family):
    if execution_family == 'c2_common':
        return CasePolicy(legacy_counts=(12,))
    if task_id == 'D4.2':
        return CasePolicy(legacy_counts=(8,), observations='multiview_video_and_reservoir_pressure',
            public_audit=pneumatic_audit,
            identity_source_dirs=('src/caesrbench/tasks/d4_2_pneumatic',))
    if task_id == 'D4.5':
        return CasePolicy(legacy_counts=(4, 12))
    return CasePolicy(legacy_counts=(12, 24),
        grouped_count=24, group_sizes=(('regular', 12), ('challenge', 12)))
