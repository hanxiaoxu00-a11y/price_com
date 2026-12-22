"""错误类型：用于区分网络失败、公开数据不可得与页面结构变化。"""


class PriceComError(Exception):
    """项目内所有可预期错误的基类。"""


class ConfigError(PriceComError):
    """配置文件缺失或格式错误。"""


class FetchError(PriceComError):
    """请求失败（网络、超时、非预期状态码）。"""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


class SourceUnavailable(PriceComError):
    """站点公开页面存在，但价格需要登录、被验证拦截或未直接展示。"""


class SchemaError(PriceComError):
    """响应结构与预期不符，或没有可用的商品记录。"""
