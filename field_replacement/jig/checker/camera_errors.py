"""Camera errors shared by the V60 acquisition adapter."""


class CameraError(RuntimeError):
    def __init__(self, message: str, original_error: BaseException | None = None):
        super().__init__(message)
        self.original_error = (
            f"{type(original_error).__name__}: {original_error}"
            if original_error is not None else None
        )


class CameraTimeoutError(CameraError):
    pass
