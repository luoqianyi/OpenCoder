# -*- coding: utf-8 -*-
"""模拟内网 OpenAI 兼容 LLM 服务，用于端到端测试网关。"""
import asyncio
import json
import time
import uuid

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

app = FastAPI()


@app.get("/v1/models")
def models():
    return {"object": "list", "data": [
        {"id": "test-chat", "object": "model", "owned_by": "mock"},
    ]}


@app.post("/v1/chat/completions")
async def chat(request: Request):
    body = await request.json()
    model = body.get("model", "test-chat")
    stream = body.get("stream", False)
    reply = f"[mock:{model}] 收到，这是模拟回复。"

    # 并发测试用：请求内容包含 slow 时延迟返回，便于验证并发上限
    raw_text = json.dumps(body.get("messages") or [], ensure_ascii=False)
    if "slow" in raw_text:
        await asyncio.sleep(1.5)

    if stream:
        async def gen():
            usage_sent = False
            for i, word in enumerate(reply.split()):
                chunk = {
                    "id": "chatcmpl-mock", "object": "chat.completion.chunk",
                    "model": model, "created": int(time.time()),
                    "choices": [{"index": 0, "delta": {"content": word + " "},
                                 "finish_reason": None}],
                }
                yield f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n"
                time.sleep(0.02)
            final = {
                "id": "chatcmpl-mock", "object": "chat.completion.chunk",
                "model": model, "created": int(time.time()),
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 21, "completion_tokens": 13, "total_tokens": 34},
            }
            yield f"data: {json.dumps(final, ensure_ascii=False)}\n\n"
            yield "data: [DONE]\n\n"

        return StreamingResponse(gen(), media_type="text/event-stream")

    prompt_chars = len(json.dumps(body.get("messages", []), ensure_ascii=False))
    return JSONResponse({
        "id": f"chatcmpl-{uuid.uuid4().hex[:8]}",
        "object": "chat.completion",
        "model": model,
        "created": int(time.time()),
        "choices": [{"index": 0, "message": {"role": "assistant", "content": reply},
                     "finish_reason": "stop"}],
        "usage": {"prompt_tokens": max(1, prompt_chars // 3),
                  "completion_tokens": 13, "total_tokens": max(1, prompt_chars // 3) + 13},
    })


@app.get("/v1/echo-auth")
async def echo_auth(request: Request):
    return {"authorization": request.headers.get("authorization", "")}
