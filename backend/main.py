# main.py
import os
import json
from typing import TypedDict, Annotated, Sequence

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from contextlib import asynccontextmanager

# LangGraph / LangChain
from langgraph.graph import StateGraph, END
from langgraph.graph.message import add_messages

from langchain_core.messages import (
    HumanMessage,
    AIMessage,
    SystemMessage,
    ToolMessage,
)

from langchain_openai import ChatOpenAI

# MCP
from langchain_mcp_adapters.client import MultiServerMCPClient

load_dotenv()

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
MCP_SERVER_URL = os.getenv(
    "MCP_SERVER_URL",
    "https://order-mcp-74afyau24q-uc.a.run.app/mcp",
)

# =========================================================
# FastAPI Models
# =========================================================

class ChatRequest(BaseModel):
    message: str
    session_id: str | None = "default"


class ChatResponse(BaseModel):
    response: str


# =========================================================
# LangGraph State
# =========================================================

class AgentState(TypedDict):
    messages: Annotated[Sequence, add_messages]


# =========================================================
# Globals
# =========================================================

llm = None
tools = None
tool_map = {}
graph = None
mcp_client = None


# =========================================================
# System Prompt
# =========================================================

SYSTEM_PROMPT = """
You are Meridian Electronics AI Customer Support Assistant.


Rules:
1. Be concise and professional.
2. Never hallucinate products/orders.
3. Always use MCP tools for product/order/customer operations.
4. Before creating orders:
   - Ensure customer is authenticated.
   - Confirm product SKU and quantity.
5. If a tool fails, explain politely.
6. Summarize important details clearly.
"""


# =========================================================
# MCP + LangGraph Initialization
# =========================================================

async def initialize_services():
    global llm, tools, tool_map, graph, mcp_client

    llm = ChatOpenAI(
        model="gpt-4o-mini",
        temperature=0,
        api_key=OPENAI_API_KEY,
    )

    # MCP Client
    mcp_client = MultiServerMCPClient(
        {
            "orders": {
                "transport": "streamable_http",
                "url": MCP_SERVER_URL,
            }
        }
    )

    tools = await mcp_client.get_tools()
    tool_map = {tool.name: tool for tool in tools}

    llm_with_tools = llm.bind_tools(tools)

    # =====================================================
    # LLM Node
    # =====================================================

    async def assistant_node(state: AgentState):
        messages = [
            SystemMessage(content=SYSTEM_PROMPT),
            *state["messages"],
        ]

        response = await llm_with_tools.ainvoke(messages)

        return {
            "messages": [response]
        }

    # =====================================================
    # Tool Node
    # =====================================================

    async def tool_node(state: AgentState):
        last_message = state["messages"][-1]

        tool_messages = []

        if not hasattr(last_message, "tool_calls"):
            return {"messages": []}

        for tool_call in last_message.tool_calls:
            tool_name = tool_call["name"]
            tool_args = tool_call.get("args", {})

            if tool_name not in tool_map:
                tool_messages.append(
                    ToolMessage(
                        content=f"Tool {tool_name} not found.",
                        tool_call_id=tool_call["id"],
                    )
                )
                continue

            try:
                result = await tool_map[tool_name].ainvoke(tool_args)

                # IMPORTANT:
                # Prevent null serialization issues
                if result is None:
                    result = "No result returned."

                if not isinstance(result, str):
                    result = json.dumps(result, indent=2, default=str)

                tool_messages.append(
                    ToolMessage(
                        content=result,
                        tool_call_id=tool_call["id"],
                    )
                )

            except Exception as e:
                tool_messages.append(
                    ToolMessage(
                        content=f"Tool execution failed: {str(e)}",
                        tool_call_id=tool_call["id"],
                    )
                )

        return {
            "messages": tool_messages
        }

    # =====================================================
    # Conditional Routing
    # =====================================================

    def should_continue(state: AgentState):
        last_message = state["messages"][-1]

        if hasattr(last_message, "tool_calls") and last_message.tool_calls:
            return "tools"

        return END

    # =====================================================
    # Build Graph
    # =====================================================

    workflow = StateGraph(AgentState)

    workflow.add_node("assistant", assistant_node)
    workflow.add_node("tools", tool_node)

    workflow.set_entry_point("assistant")

    workflow.add_conditional_edges(
        "assistant",
        should_continue,
        {
            "tools": "tools",
            END: END,
        },
    )

    workflow.add_edge("tools", "assistant")

    graph = workflow.compile()


# =========================================================
# FastAPI Lifespan
# =========================================================

@asynccontextmanager
async def lifespan(app: FastAPI):
    await initialize_services()
    yield

    # cleanup
    global mcp_client

    if mcp_client:
        try:
            await mcp_client.aclose()
        except Exception:
            pass


app = FastAPI(
    title="Meridian AI Support Backend",
    lifespan=lifespan,
)

# =========================================================
# CORS
# =========================================================

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # tighten in production
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# =========================================================
# Health Check
# =========================================================

@app.get("/")
async def root():
    return {
        "status": "ok",
        "service": "Meridian AI Support Backend"
    }


# =========================================================
# Chat Endpoint
# =========================================================

@app.post("/chat", response_model=ChatResponse)
async def chat(request: ChatRequest):
    global graph

    if not graph:
        raise HTTPException(
            status_code=500,
            detail="Graph not initialized"
        )

    try:
        result = await graph.ainvoke(
            {
                "messages": [
                    HumanMessage(content=request.message)
                ]
            }
        )

        messages = result["messages"]

        final_response = ""

        for msg in reversed(messages):
            if isinstance(msg, AIMessage):
                if msg.content:
                    final_response = msg.content
                    break

        return ChatResponse(response=final_response)

    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=str(e),
        )


# =========================================================
# Run:
# uvicorn main:app --reload
# =========================================================