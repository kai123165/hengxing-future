"""Per-run model observations, inherited by child tasks through contextvars."""
from contextvars import ContextVar

model_observer=ContextVar('model_observer',default=None)

def observe(event_type,**payload):
    callback=model_observer.get()
    if callback:callback(event_type,'model','running','模型调用已发起' if event_type=='model.started' else '模型调用已返回',**payload)

def counters():
    return {'tool_calls':0,'model_calls':0,'usage_responses':0,'prompt_tokens':0,'completion_tokens':0,'total_tokens':0}

def collect(counts,event_type,payload):
    if event_type=='tool.started':counts['tool_calls']+=1
    if event_type=='model.started':counts['model_calls']+=1
    usage=payload.get('usage')
    if event_type=='model.finished' and isinstance(usage,dict) and all(type(usage.get(k)) is int and usage[k]>=0 for k in ('prompt_tokens','completion_tokens','total_tokens')):
        counts['usage_responses']+=1
        for key in ('prompt_tokens','completion_tokens','total_tokens'):counts[key]+=usage[key]

def snapshot(counts,elapsed_seconds):
    return {'elapsed_seconds':round(elapsed_seconds,3),'tool_calls':counts['tool_calls'],'model_calls':counts['model_calls'],
        'token_usage':{k:counts[k] for k in ('prompt_tokens','completion_tokens','total_tokens')} if counts['usage_responses'] else None,
        'token_usage_complete':counts['model_calls']>0 and counts['usage_responses']==counts['model_calls'],
        'cost_amount':None}
