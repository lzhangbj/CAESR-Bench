"""Feedback switches for irreversible D7 episodes."""
from dataclasses import dataclass
from .d9_feedback import FeedbackConfig as BaseFeedbackConfig


@dataclass(frozen=True)
class FeedbackConfig(BaseFeedbackConfig):
    allow_rewind: bool = False

    @classmethod
    def parse(cls, value=None):
        result = super().parse(value)
        if result.allow_rewind:
            raise ValueError('D7 forbids rewind')
        return result
