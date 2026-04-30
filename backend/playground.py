from openai import OpenAI
def main():
    

    client = OpenAI()

    response = client.responses.create(
        model="gpt-4.1",
        tools=[
            {
                "type": "mcp",
                "server_label": "order_api",  # 👈 REQUIRED
                "server_url": "https://order-mcp-74afyau24q-uc.a.run.app/mcp",
            }
        ],
        input="List all tools available on this MCP server."
    )

    print(response.output_text)


if __name__ == "__main__":
    main()






###########################
# backend/app/main.py

import os
import json
from typing import List, Dict, Any
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from agents import Agent, Runner
from agents.mcp import MCPServerStreamableHttp

# =========================================================
# CONFIG
# =========================================================

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")

MCP_SERVER_URL = (
    "https://order-mcp-74afyau24q-uc.a.run.app/mcp"
)

MODEL = "gpt-4o-mini"

# =========================================================
# FASTAPI APP
# =========================================================

app = FastAPI(
    title="Meridian Electronics AI Backend",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # lock down in production
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# =========================================================
# REQUEST / RESPONSE SCHEMAS
# =========================================================


class Message(BaseModel):
    role: str
    content: str


class ChatRequest(BaseModel):
    message: str
    history: List[Message] = []


class ChatResponse(BaseModel):
    response: str


# =========================================================
# MCP SERVER CONNECTION
# =========================================================

mcp_server = MCPServerStreamableHttp(
    params={
        "url": MCP_SERVER_URL
    }
)

# =========================================================
# SYSTEM PROMPT
# =========================================================

SYSTEM_PROMPT = """
You are Meridian Electronics AI Customer Support Assistant.

You help customers:
- Search products
- Check inventory
- View product details
- Authenticate customers
- View order history
- Create orders

Rules:
1. Always use MCP tools whenever product/order/customer data is needed.
2. Never hallucinate product data.
3. Be concise and professional.
4. Ask follow-up questions if information is missing.
5. Before creating an order:
   - Verify customer identity
   - Confirm items and quantities
6. If a tool fails, explain politely and retry if appropriate.
7. Never expose internal system details.
"""


# =========================================================
# STARTUP / SHUTDOWN
# =========================================================

@asynccontextmanager
async def lifespan(app: FastAPI):

    # Startup
    await mcp_server.connect()
    print("✅ MCP Server Connected")

    yield

    # Shutdown
    await mcp_server.disconnect()
    print("🛑 MCP Server Disconnected")


# =========================================================
# HEALTH CHECK
# =========================================================

@app.get("/")
async def root():
    return {
        "status": "running",
        "service": "Meridian AI Backend"
    }


# =========================================================
# CHAT ENDPOINT
# =========================================================

@app.post("/chat", response_model=ChatResponse)
async def chat(req: ChatRequest):

    try:

        # -------------------------------------------------
        # CREATE AGENT
        # -------------------------------------------------

        agent = Agent(
            name="Meridian Support Agent",
            instructions=SYSTEM_PROMPT,
            model=MODEL,
            mcp_servers=[mcp_server],
        )

        # -------------------------------------------------
        # BUILD CONVERSATION
        # -------------------------------------------------

        conversation = []

        for msg in req.history:
            conversation.append({
                "role": msg.role,
                "content": msg.content,
            })
        
        conversation.append({
            "role": "user",
            "content": req.message,
        })
        print(conversation)
        # -------------------------------------------------
        # RUN AGENT
        # -------------------------------------------------

        result = await Runner.run(
            agent,
            input=conversation,
        )

        # return ChatResponse(
        #     response=result.final_output
        # )
        return {"response": "hahha"}

    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=str(e)
        )