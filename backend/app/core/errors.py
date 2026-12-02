class AppError(Exception):
    """Domain error rendered as {"error": {"code", "message", "details"}} by the API layer."""

    status_code = 400

    def __init__(self, code: str, message: str, status_code: int | None = None, details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details
        if status_code is not None:
            self.status_code = status_code
