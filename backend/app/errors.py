import re
import httpx

PUBLIC={
 'AGENT_UNAVAILABLE':'没有启用且具有所需工具权限的Agent，请检查成员配置。',
 'MODEL_TIMEOUT':'模型生成方案超时，本次查询结果已保留，请稍后重试。',
 'MODEL_NOT_CONFIGURED':'云端模型尚未配置，请检查服务配置。',
 'MODEL_HTTP_401':'云端模型认证失败，请检查模型密钥。',
 'MODEL_HTTP_402':'云端模型账户余额不足，请检查供应商账户。',
 'MODEL_HTTP_403':'云端模型访问被拒绝，请检查账户权限。',
 'MODEL_HTTP_429':'云端模型请求过于频繁，请稍后重试。',
 'MODEL_INVALID_JSON':'模型未能返回有效的结构化结果，请重试。',
 'TOOL_PLAN_INVALID':'专项查询的工具计划未通过校验，自动校正后仍未成功，请重试。',
 'TOOL_PERMISSION_DENIED':'查询选择了未授权工具，已阻止执行，请检查工具授权。',
 'NO_AUTHORIZED_TOOL':'这类查询还没有可用的已授权工具，请检查 MCP。',
 'TOOL_ARGUMENTS_INVALID':'查询工具参数不正确，自动校正后仍未成功，请重试。',
 'TOOL_RETURNED_ERROR':'外部查询服务返回错误，本次未取得有效资源信息。',
 'TOOL_RETURNED_ERROR_TEXT':'外部查询服务未能完成查询，请稍后重试。',
 'RAIL_STATION_NOT_FOUND':'铁路服务未识别出发地或目的地，请在出行条件中填写具体城市或车站后重新规划。',
 'TOOL_RATE_LIMIT':'外部查询服务触发限流，请稍后重试。',
 'TOOL_AUTH_FAILED':'外部查询服务认证或权限检查失败，请检查对应服务配置。',
 'TOOL_QUOTA_EXCEEDED':'外部查询服务额度已用尽，请检查供应商配额。',
 'CAPABILITY_UNAVAILABLE':'这类查询没有已连接的授权工具，请检查 MCP。',
 'TOOL_CONNECTION_FAILED':'外部查询服务连接失败，请检查服务状态或稍后重试。',
 'EXECUTION_TIMEOUT':'查询超时，重试后仍未完成，请稍后重试。',
 'EXECUTION_CONNECTION_LOST':'查询连接意外中断，已保留出行条件和查询结果，请重试。',
 'PLAN_FORMAT_INVALID':'行程方案的结构未通过校验，自动校正后仍未成功，请重试。',
 'NARRATIVE_FORMAT_INVALID':'详细攻略正文未通过完整性校验，已保留查询和排程结果，请重试。',
}
class ExecutionError(RuntimeError):
    def __init__(self,code,node=None,task_id=None,tool=None,diagnostic=None):
        super().__init__(code);self.code=code;self.node=node;self.task_id=task_id;self.tool=tool;self.diagnostic=diagnostic

def describe(exc):
    if isinstance(exc,BaseExceptionGroup):
        errors=[describe(e) for e in exc.exceptions]
        return next((e for e in errors if e['code']!='EXECUTION_FAILED'),errors[0])
    code=getattr(exc,'code',None)
    if code is None:
        message=str(exc)
        match=re.match(r'^(MODEL_HTTP_\d{3}|[A-Z][A-Z_]+)(?:$|[:：])',message)
        code=match[1] if match else 'EXECUTION_TIMEOUT' if isinstance(exc,TimeoutError) else 'EXECUTION_FAILED'
        if isinstance(exc,(ConnectionError,httpx.NetworkError,httpx.RemoteProtocolError)):code='EXECUTION_CONNECTION_LOST'
    message=PUBLIC.get(code,'执行未能完成，请稍后重试；可在执行链路查看失败的任务。')
    return dict(code=code,message=message,node=getattr(exc,'node',None),task_id=getattr(exc,'task_id',None),tool=getattr(exc,'tool',None))
