"""Photo scan failures with the shared API error envelope."""

from core.errors import ApiException


class PhotoScanError(ApiException):
    """A photo error safe to return to the client."""


class OpenRouterUnavailableError(Exception):
    pass


class OpenRouterResponseError(Exception):
    pass


class GemmaAnswerFormatError(Exception):
    stage = "answer_validation"

    def __init__(self, *diagnostics: str):
        super().__init__()
        self.diagnostics = diagnostics or ("candidate: 項目または型が不正",)


class GemmaAnswerEmptyError(GemmaAnswerFormatError):
    stage = "answer_empty"


class GemmaAnswerJSONError(GemmaAnswerFormatError):
    stage = "answer_json"


class GemmaAnswerIncompleteError(GemmaAnswerFormatError):
    stage = "answer_incomplete"
