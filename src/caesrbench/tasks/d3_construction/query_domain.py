"""Effective public domains narrower than native channel storage bounds."""
import math


def validate_scoring_queries(queries,contract):
    from .dress import is_dress,validate_queries
    if is_dress(contract):return validate_queries(queries)
    task=contract['task_id']
    if task=='D3.5' and any(q['controls'] for q in queries):
        raise ValueError('Image horse uses time-driven animation without controls')
    if task=='D3.4':raise ValueError('D3.4 requires the current dress profile')
    return
