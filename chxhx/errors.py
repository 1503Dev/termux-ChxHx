"""chxhx 的异常类型。"""


class ChxhxError(Exception):
    """所有可预期错误的基类。"""


class ConfigError(ChxhxError):
    pass


class ApiError(ChxhxError):
    def __init__(self, message, status=None, retryable=False, body=""):
        super().__init__(message)
        self.status = status
        self.retryable = retryable
        self.body = body or ""


class ToolError(ChxhxError):
    pass


class RequirementError(ChxhxError):
    pass


class MaterialError(ChxhxError):
    pass


class BuildError(ChxhxError):
    pass


class AgentError(ChxhxError):
    pass
