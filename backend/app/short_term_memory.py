"""Bounded per-session working memory; original messages stay in the chat log."""
import os

def setting(name,default,low,high):
    try:return min(high,max(low,int(os.getenv(name,str(default)))))
    except (TypeError,ValueError):return default

def excerpt(text,limit):
    if len(text)<=limit:return text
    marker='\n[这条较早回复过长，中间部分已从短期上下文省略]\n'
    remaining=max(0,limit-len(marker));head=remaining//2
    return text[:head]+marker+text[-(remaining-head):] if remaining>1 else text[:limit]

def window(session):
    max_turns=setting('CHAT_MEMORY_TURNS',20,1,100)
    max_chars=setting('CHAT_MEMORY_MAX_CHARS',24000,12000,120000)
    source=session.get('messages',[])
    cursor=session.get('memory_reset_after')
    if cursor:
        position=next((i for i,m in enumerate(source) if m.get('id')==cursor),None)
        source=source[position+1:] if position is not None else []
    groups=[]
    for m in source:
        role=m.get('role');text=m.get('text')
        if role not in ('user','assistant') or not isinstance(text,str) or not text.strip():continue
        if role=='user':groups.append([])
        if not groups:continue
        # Keep full user input (the API caps it at 10,000 characters). Retain
        # both ends of large assistant replies instead of losing the new turn.
        clipped=role=='assistant' and len(text)>6000
        if clipped:text=excerpt(text,6000)
        groups[-1].append({'role':role,'content':text,'clipped':clipped})
    chosen=[];used=0
    for group in reversed(groups[-max_turns:]):
        size=sum(len(m['content']) for m in group)
        if used+size>max_chars:
            # A completed turn may contain several asynchronous tool replies.
            # Preserve its user message and the latest reply if it alone is huge.
            remaining=max_chars-used
            if remaining>=len(group[0]['content'])+100:
                reduced=[group[0]]
                if len(group)>1:
                    remaining-=len(group[0]['content'])
                    last=group[-1]
                    if remaining>100:
                        text=last['content']
                        if len(text)>remaining:text=excerpt(text,remaining)
                        reduced.append({**last,'content':text,'clipped':True})
                chosen.append(reduced);used+=sum(len(m['content']) for m in reduced)
            break
        chosen.append(group);used+=size
    selected=[m for group in reversed(chosen) for m in group]
    info=dict(scope='current_session',max_turns=max_turns,max_chars=max_chars,included_turns=len(chosen),included_messages=len(selected),used_chars=used,
        omitted_turns=len(groups)-len(chosen),clipped_replies=sum(m['clipped'] for m in selected),reset=bool(cursor))
    info['history_trimmed']=bool(info['omitted_turns'] or info['clipped_replies'] or cursor)
    return [{k:m[k] for k in ('role','content')} for m in selected],info
