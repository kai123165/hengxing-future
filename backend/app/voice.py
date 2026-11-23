import io, os, wave
import httpx
from fastapi import HTTPException

async def transcribe_audio(data):
    if len(data)>8*1024*1024:raise HTTPException(413,'录音过大，请控制在两分钟内。')
    try:
        with wave.open(io.BytesIO(data),'rb') as audio:
            if audio.getsampwidth()!=2 or audio.getnchannels() not in (1,2) or audio.getframerate() not in (8000,16000,22050,24000,32000,44100,48000):raise ValueError()
            duration=audio.getnframes()/audio.getframerate()
            if duration<=0 or duration>120:raise ValueError()
    except (wave.Error,EOFError,ValueError):raise HTTPException(422,'录音格式无效或时长超过两分钟，请重新录制。') from None
    key=os.getenv('MODEL_API_KEY','')
    if not key:raise HTTPException(409,'尚未配置语音服务凭据。')
    async with httpx.AsyncClient(timeout=90) as client:
        try:response=await client.post('https://api.deepseek.com/v1/tools/asr',headers={'Authorization':'Bearer '+key},files={'file':('voice.wav',data,'audio/wav')})
        except httpx.RequestError:raise HTTPException(502,'语音转写服务连接失败，请稍后重试。') from None
    if response.is_error:
        message={401:'语音服务认证失败，请检查 API 配置。',402:'语音服务账户余额不足。',429:'语音服务繁忙，请稍后重试。',503:'语音服务暂时不可用，请稍后重试。'}.get(response.status_code,'语音转写未完成，请重新录制或继续打字。')
        raise HTTPException(502,message)
    try:text=response.json()['text'].strip()
    except (ValueError,KeyError,TypeError,AttributeError):raise HTTPException(502,'语音服务未返回有效文字，请重试。') from None
    if not text:raise HTTPException(422,'没有识别到清晰语音，请重新录制。')
    return {'text':text}
