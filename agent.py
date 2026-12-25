# agent.py - 基于 LangGraph + 原生 Function Calling
from typing import Annotated, Dict, Any, List, TypedDict

from langchain_openai import ChatOpenAI
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.graph import StateGraph, END
from langgraph.graph.message import add_messages

from config import logger, API_KEY, BASE_URL, MODEL_NAME, TEMPERATURE, MAX_AGENT_STEPS
from tools import get_tools
from dsml_parser import parse_dsml_tool_calls, DSMLStreamFilter


class RAGAgent:
    """
    基于 LangGraph 的 Agent，使用「原生 Function Calling」驱动工具调用。

    对比旧版手写正则解析 ReAct 文本（Action:/Final Answer:）：
      - 工具调用由模型结构化输出 tool_calls，无需解析字符串，解析稳定
      - tool_call_id 由框架生成，ToolMessage 严格匹配，天然支持多工具并行
      - 终止条件直接看最后一个 AIMessage 是否带 tool_calls，逻辑更简单可靠
    """

    def __init__(self, max_steps: int = MAX_AGENT_STEPS):
        # ChatOpenAI 走 OpenAI 兼容协议接入 Qwen（DashScope）
        self.llm = ChatOpenAI(
            api_key=API_KEY,
            base_url=BASE_URL,
            model=MODEL_NAME,
            temperature=TEMPERATURE,
            timeout=60.0,
            max_tokens=2048,
        )
        self.tools = get_tools()
        # 把工具 schema 绑定到模型：模型输出结构化的 tool_calls
        self.llm_with_tools = self.llm.bind_tools(self.tools)

        self.max_steps = max_steps
        self.thought_process: List[str] = []
        self.tool_results: List[str] = []
        self.current_step = 0

        self.graph = self._build_graph()
        logger.info(f"Agent初始化完成，工具数: {len(self.tools)}，最大步数: {max_steps}")

    # ------------------------------------------------------------------
    # 图构建
    # ------------------------------------------------------------------
    def _build_graph(self):
        class GraphState(TypedDict):
            # add_messages reducer：节点返回 {"messages": [新消息]} 时自动追加到历史
            messages: Annotated[List, add_messages]
            step: int

        def agent_node(state: GraphState) -> GraphState:
            """Agent 决策节点：调用绑定了工具的 LLM"""
            self.current_step += 1
            logger.info(f"Agent 第 {self.current_step}/{self.max_steps} 步决策")

            # invoke 返回 AIMessage：要么带 tool_calls，要么是最终回答 content
            ai_msg = self.llm_with_tools.invoke(state["messages"])

            # 兜底：部分模型把工具调用输出成 DSML 文本标记而非原生 tool_calls
            if not ai_msg.tool_calls and isinstance(ai_msg.content, str):
                clean_text, dsml_calls = parse_dsml_tool_calls(ai_msg.content)
                if dsml_calls:
                    logger.info(f"解析到 {len(dsml_calls)} 个 DSML 工具调用（非流式）")
                    ai_msg = AIMessage(content=clean_text, tool_calls=dsml_calls)

            # 记录思考过程
            if ai_msg.tool_calls:
                self.thought_process.append(
                    "调用工具: " + ", ".join(tc["name"] for tc in ai_msg.tool_calls)
                )
            else:
                self.thought_process.append(ai_msg.content or "")

            return {"messages": [ai_msg], "step": self.current_step}

        def tool_node(state: GraphState) -> GraphState:
            """工具执行节点：遍历 AIMessage 里的所有 tool_calls，逐个执行并回填结果"""
            last_msg = state["messages"][-1]
            tool_messages: List[ToolMessage] = []

            for tc in last_msg.tool_calls:
                tool = next((t for t in self.tools if t.name == tc["name"]), None)
                if tool is None:
                    result = f"未知工具: {tc['name']}"
                    logger.error(result)
                else:
                    logger.info(f"执行工具 {tool.name}({tc['args']})")
                    try:
                        result = tool.invoke(tc["args"])
                    except Exception as e:
                        logger.error(f"工具执行失败: {e}")
                        result = f"工具执行出错: {str(e)}"

                self.tool_results.append(result)
                tool_messages.append(
                    ToolMessage(content=result, tool_call_id=tc["id"])
                )

            return {"messages": tool_messages}

        def should_continue(state: GraphState) -> str:
            """决定流程走向：还有工具调用就继续，否则结束"""
            if state["step"] >= self.max_steps:
                logger.warning(f"达到最大步数 {self.max_steps}，强制结束")
                return "end"

            last_msg = state["messages"][-1]
            if getattr(last_msg, "tool_calls", None):
                return "tool"
            return "end"

        builder = StateGraph(GraphState)
        builder.add_node("agent", agent_node)
        builder.add_node("tool", tool_node)
        builder.set_entry_point("agent")
        builder.add_conditional_edges("agent", should_continue, {
            "tool": "tool",
            "end": END,
        })
        builder.add_edge("tool", "agent")

        return builder.compile()

    # ------------------------------------------------------------------
    # 运行
    # ------------------------------------------------------------------
    def run(self, question: str, context: str = "") -> Dict[str, Any]:
        logger.info(f"Agent启动，用户问题: {question}")

        # 重置状态
        self.thought_process = []
        self.tool_results = []
        self.current_step = 0

        system_prompt = (
            "你是一个智能问答Agent，可以调用以下工具：\n"
            "1. search_knowledge_base(query)：从知识库检索技术论文/行业报告内容；\n"
            "2. query_database(sql)：对本地业务数据库执行只读 SQL 查询；\n"
            "3. get_current_time()：获取当前日期时间。\n"
            "根据问题选择合适工具；工具结果足以回答时，直接给出最终回答。"
        )

        user_prompt = f"""用户问题：{question}

{context}

请基于以上上下文回答。若需要知识库内容或业务数据，请先调用对应工具。"""

        initial_messages = [
            SystemMessage(content=system_prompt),
            HumanMessage(content=user_prompt),
        ]

        try:
            result = self.graph.invoke({
                "messages": initial_messages,
                "step": 0,
            })

            final_answer = self._extract_final_answer(result["messages"], question)
            return {
                "question": question,
                "final_answer": final_answer,
                "steps": self.current_step,
                "thought_process": self.thought_process,
                "tool_results": self.tool_results,
            }
        except Exception as e:
            logger.error(f"Agent运行失败: {e}")
            import traceback
            logger.error(traceback.format_exc())
            return {
                "question": question,
                "final_answer": f"运行出错: {str(e)}",
                "steps": 0,
                "thought_process": [],
                "tool_results": [],
            }

    def _extract_final_answer(self, messages: List, question: str) -> str:
        """从消息历史里提取最终回答：倒序找第一个带文本内容的 AIMessage"""
        for msg in reversed(messages):
            if isinstance(msg, AIMessage) and msg.content:
                if isinstance(msg.content, str):
                    return parse_dsml_tool_calls(msg.content)[0]
                return msg.content

        response_llm = self.llm.invoke([{"role":"user", "content":question}])
        response_res = "Agent直接回复:\n" + response_llm.content
        return response_res

    def run_stream(self, question: str, context: str = ''):
        """
        混合流式：
          - 需要调工具时：用 self.llm_with_tools.invoke()（非流式，兼容 DashScope）
          - 最终回答时：用 self.llm.stream(messages)（无 tools，真流式，兼容）
        避开 DashScope 的 "stream + tools" 返回空 chunk 的兼容问题。
        """
        import traceback
        from langchain_core.messages import (
            SystemMessage, HumanMessage, AIMessage, ToolMessage,
        )

        logger.info(f'[Stream] Agent start: {question}')
        self.thought_process = []
        self.tool_results = []
        self.current_step = 0

        system_prompt = (
            "你是一个智能问答Agent，可以调用以下工具:\n"
            "1. search_knowledge_base(query): 从知识库检索内容;\n"
            "2. query_database(sql): 对本地业务数据库执行只读SQL\n"
            "3. get_current_time(): 获取当前时间.\n"
            "根据问题选择合适工具；足够回答时直接给出最终回答."
        )
        user_prompt = (
            f'用户问题：{question}\n\n{context}\n\n'
            f'请基于以上上下文回答。若需要知识库内容或业务数据，请先调用对应工具.'
        )

        messages = [
            SystemMessage(content=system_prompt),
            HumanMessage(content=user_prompt),
        ]
        max_steps = self.max_steps
        final_answer = ''

        def _yield_result():
            return {
                'event': 'result',
                'data': {
                    'final_answer': final_answer,
                    'steps': self.current_step,
                    'thought_process': self.thought_process,
                    'tool_results': self.tool_results,
                },
            }

        while True:
            # ---------- 步数上限 ----------
            if self.current_step >= max_steps:
                final_answer = final_answer or "（已达到最大步数，未能得出最终回答）"
                yield _yield_result()
                break

            self.current_step += 1
            step_info = f'Step {self.current_step}/{max_steps}'
            self.thought_process.append(step_info)
            yield {'event': 'thinking', 'content': ', '.join(self.thought_process)}

            # ---------- 第一步：invoke 判断是否要调工具 ----------
            try:
                ai_msg = self.llm_with_tools.invoke(messages)
            except GeneratorExit:
                logger.warning('[Stream] Client disconnected mid-invoke')
                break
            except Exception as e:
                tb_str = traceback.format_exc()
                logger.error(f'[Stream] LLM invoke error: {e}')
                for tb_line in tb_str.splitlines():
                    logger.error(tb_line)
                yield {'event': 'error', 'content': f'LLM invoke failed: {str(e)}'}
                final_answer = f'Runtime error: {str(e)}'
                yield _yield_result()
                break

            tool_calls = getattr(ai_msg, 'tool_calls', None) or []

            # ---------- 兜底：DSML 文本标记形式的工具调用 ----------
            if not tool_calls and isinstance(ai_msg.content, str):
                clean_text, dsml_calls = parse_dsml_tool_calls(ai_msg.content)
                if dsml_calls:
                    logger.info(f'[Stream] 解析到 {len(dsml_calls)} 个 DSML 工具调用')
                    ai_msg = AIMessage(content=clean_text, tool_calls=dsml_calls)
                    tool_calls = dsml_calls

            # ---------- 有工具调用：执行工具，继续循环 ----------
            if tool_calls:
                messages.append(ai_msg)
                yield from self._run_tools_stream(messages, tool_calls)
                continue

            # ---------- 无工具调用：用无 tools 的 llm.stream 真流式输出最终回答 ----------
            # 注意：ai_msg.content 已有完整回答；stream 再流式重放一遍给前端打字机效果。
            # 若担心重复请求，可以直接用 ai_msg.content 分块 yield（假流式）——见下方注释。
            ai_content = ''
            stream_filter = DSMLStreamFilter()
            try:
                for chunk in self.llm.stream(messages):
                    text_val = getattr(chunk, 'content', None)
                    if isinstance(text_val, str) and text_val:
                        ai_content += text_val
                        safe_text = stream_filter.feed(text_val)
                        if safe_text:
                            yield {'event': 'delta', 'content': safe_text}
            except GeneratorExit:
                logger.warning('[Stream] Client disconnected mid-stream')
                break
            except Exception as e:
                # stream 失败 → 兜底用 invoke 的 content（至少能返回回答）
                logger.warning(f'[Stream] llm.stream failed, fallback to invoke content: {e}')
                fallback = getattr(ai_msg, 'content', '') or ''
                if fallback:
                    ai_content = fallback
                    stream_filter = DSMLStreamFilter()  # 丢弃半截缓冲，避免与兜底文本重复
                    yield {'event': 'delta', 'content': fallback}

            # 冲刷过滤器里扣住的正常尾部文本（未闭合的 DSML 块会被丢弃）
            tail = stream_filter.flush()
            if tail:
                yield {'event': 'delta', 'content': tail}

            # 如果 stream 啥也没拿到，用 invoke 的 content 兜底
            if not ai_content:
                ai_content = getattr(ai_msg, 'content', '') or ''
                if ai_content:
                    yield {'event': 'delta', 'content': ai_content}

            # ---------- 最终回答里仍混有 DSML 工具调用：执行后继续循环 ----------
            clean_answer, late_calls = parse_dsml_tool_calls(ai_content)
            if late_calls and self.current_step < max_steps:
                logger.info(f'[Stream] 最终回答中解析到 {len(late_calls)} 个 DSML 工具调用，继续执行')
                messages.append(AIMessage(content=clean_answer, tool_calls=late_calls))
                yield from self._run_tools_stream(messages, late_calls)
                continue

            final_answer = clean_answer or '（模型未能生成有效回答，请重试）'
            yield _yield_result()
            break

        return {
            'final_answer': final_answer,
            'steps': self.current_step,
            'thought_process': self.thought_process,
            'tool_results': self.tool_results,
        }

    def _run_tools_stream(self, messages, tool_calls):
        """执行一批 tool_calls，把 ToolMessage 回填进 messages 并 yield 工具事件。"""
        tool_names = [tc.get('name', '?') for tc in tool_calls]
        self.thought_process.append('调用工具: ' + ', '.join(tool_names))
        yield {'event': 'tool_start', 'content': '正在调用工具: ' + ', '.join(tool_names)}
        for tc in tool_calls:
            tobj = next((t for t in self.tools if t.name == tc.get('name')), None)
            try:
                result = tobj.invoke(tc.get('args', {})) if tobj else f'Unknown tool: {tc.get("name")}'
            except Exception as ex:
                result = f'Tool error: {str(ex)}'
            self.tool_results.append(result)
            messages.append(ToolMessage(
                content=result,
                tool_call_id=tc.get('id', ''),
            ))
            yield {'event': 'tool_done', 'content': result[:300]}
