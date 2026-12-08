"""Exceptions the app raises on purpose, so the API can turn them into clear messages."""


class AppError(Exception):
    """Base class for expected, user-facing failures."""


class LLMError(AppError):
    """The language model could not be reached or returned something unusable."""


class LLMRefusalError(LLMError):
    """The model declined the request."""


class UnsafeCodeError(AppError):
    """Generated code tried to do something a report step has no business doing."""


class DatasetMissingError(AppError):
    """The orders dataset has not been generated yet."""
