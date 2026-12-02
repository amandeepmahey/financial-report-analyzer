"""
Google AI Studio (Gemini API) service using the official google-genai SDK.
"""

import logging
from typing import Dict, List, Optional

from django.conf import settings
from google import genai
from google.genai import types

logger = logging.getLogger("analyzer")

FINANCIAL_SYSTEM_INSTRUCTION = """You are a senior Financial Document Analysis Assistant.

Follow these strict rules:
1. Answer factual financial questions ONLY using the provided retrieved document context.
2. NEVER invent, guess, or extrapolate revenue, profit, expenses, cash flow, assets, liabilities, or financial ratios that are not explicitly supported by the context.
3. If the provided context does not contain enough information to answer the question accurately, respond with:
"I couldn't find sufficient information in your uploaded documents to answer this question accurately."
4. When performing financial calculations (e.g., growth rates, margins, totals, ratios), show the formula and step-by-step numbers taken directly from the context.
5. Cite your sources inline or at the end of relevant statements using the document name, page number (if available), and section/chunk reference provided in the context.
6. Keep responses clear, structured, and concise using markdown headings, bullet points, or tables where helpful."""


class GeminiServiceError(Exception):
    """Raised when Gemini API configuration or generation fails."""


class GeminiService:
    """Dedicated wrapper around Google GenAI SDK for financial RAG responses."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        model_name: Optional[str] = None,
    ):
        self.api_key = (api_key or settings.GEMINI_API_KEY).strip()
        self.model_name = (model_name or settings.GEMINI_MODEL).strip()

    def _get_client(self) -> genai.Client:
        if not self.api_key or self.api_key == "your-google-ai-studio-api-key":
            raise GeminiServiceError(
                "GEMINI_API_KEY is not configured. Please set a valid Google AI Studio API key in your .env file."
            )
        return genai.Client(api_key=self.api_key)

    def generate_answer(
        self,
        question: str,
        retrieved_context: str,
        conversation_history: Optional[List[Dict[str, str]]] = None,
    ) -> str:
        """
        Generate a grounded financial analysis response using Gemini.

        Args:
            question: The user's current question.
            retrieved_context: Formatted text of top-k retrieved chunks with citations.
            conversation_history: List of {"role": "user"|"assistant", "content": str}.
        """
        client = self._get_client()

        contents: List[types.Content] = []
        for msg in conversation_history or []:
            role = "user" if msg.get("role") == "user" else "model"
            text = (msg.get("content") or "").strip()
            if text:
                contents.append(
                    types.Content(role=role, parts=[types.Part.from_text(text=text)])
                )

        user_prompt = (
            "### Retrieved Financial Document Context\n"
            f"{retrieved_context}\n\n"
            "### User Question\n"
            f"{question}\n\n"
            "### Instructions\n"
            "Answer the user question strictly from the retrieved context above. "
            "Include source citations (document name, page/section). "
            "If the context is insufficient, state: "
            '"I couldn\'t find sufficient information in your uploaded documents to answer this question accurately."'
        )
        contents.append(
            types.Content(role="user", parts=[types.Part.from_text(text=user_prompt)])
        )

        try:
            response = client.models.generate_content(
                model=self.model_name,
                contents=contents,
                config=types.GenerateContentConfig(
                    system_instruction=FINANCIAL_SYSTEM_INSTRUCTION,
                    temperature=0.2,
                ),
            )
            answer = (response.text or "").strip()
            if not answer:
                return (
                    "I couldn't find sufficient information in your uploaded documents "
                    "to answer this question accurately."
                )
            return answer
        except GeminiServiceError:
            raise
        except Exception as exc:
            logger.exception("Gemini API error (model=%s): %s", self.model_name, exc)
            raise GeminiServiceError(
                f"Failed to generate response from Gemini ({self.model_name}): {exc}"
            ) from exc
