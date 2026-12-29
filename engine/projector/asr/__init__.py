"""Speech recognition: backends (local Whisper, cloud Deepgram), streaming, biasing, scoring."""

from projector.asr.base import AsrBackend, TranscriptUpdate, Word
from projector.asr.streaming import LocalAgreementStreamer

__all__ = ["AsrBackend", "LocalAgreementStreamer", "TranscriptUpdate", "Word"]
