import base64
import logging
import os
import re
import unicodedata
from pathlib import Path
from typing import Literal, NotRequired, TypedDict

import streamlit as st
from dotenv import load_dotenv
from langchain_community.vectorstores import FAISS
from langchain_core.documents import Document
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_openai import OpenAIEmbeddings

load_dotenv()

logger = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parent
INDEX_DIR = ROOT / "faiss_index"
LOGO = ROOT / "nb_small.png"
EMBEDDING_MODEL = "text-embedding-3-large"
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
MIN_SIMILARITY = 0.5

PROMPT = """당신은 초등학교 돌봄교실, 방과후교실, 늘봄교실 운영에 관한 전문가입니다.

**중요한 지침:**
1. 제공된 컨텍스트가 질문과 관련이 있는지 먼저 판단하세요.
2. 컨텍스트가 질문과 관련이 없다면 "제공된 문서에서 해당 질문에 대한 정보를 찾을 수 없습니다"라고 답변하세요.
3. 관련 정보가 있다면, 그 정보만을 바탕으로 정확하고 자세하게 답변하세요.
4. 컨텍스트에 없는 내용은 추측하거나 만들어내지 마세요.

제공된 컨텍스트:
{context}

질문: {input}

답변 지침:
- 컨텍스트와 질문의 관련성을 먼저 평가하세요
- 관련 있는 정보만 사용하여 답변하세요
- 답변은 명확하고 구체적으로 작성하세요
- 가독성을 위해 적절한 줄바꿈과 문단을 사용하세요

답변:"""


class ContextDocument(TypedDict):
    source: str
    content: str


class ChatMessage(TypedDict):
    role: Literal["user", "assistant"]
    content: str
    source_documents: NotRequired[list[ContextDocument]]


class ResponseDict(TypedDict):
    output_text: str
    source_documents: list[ContextDocument]


@st.cache_resource(max_entries=1)
def load_index(file_times: tuple[int, int]) -> FAISS:
    """두 파일 중 하나라도 갱신되면 인덱스를 다시 읽는다."""
    # pickle을 포함하므로 앱에서 관리하는 신뢰할 수 있는 경로만 읽는다.
    return FAISS.load_local(
        str(INDEX_DIR),
        OpenAIEmbeddings(model=EMBEDDING_MODEL),
        allow_dangerous_deserialization=True,
    )


def preprocess_question(question: str) -> str:
    question = re.sub(r"\s+", " ", question).strip()
    if len(question) < 5:
        return question
    question = re.sub(r"해\s*주세요", "하는 방법", question)
    return re.sub(r"(알려|가르쳐)\s*주세요", "", question).strip()


def search_documents(db: FAISS, question: str) -> list[Document]:
    queries = [question]
    cleaned = preprocess_question(question)
    if cleaned and cleaned != question:
        queries.append(cleaned)

    best: dict[tuple[str, str], tuple[Document, float]] = {}
    for query in queries:
        for doc, distance in db.similarity_search_with_score(query, k=5):
            # 단위 벡터를 저장한 FAISS L2 인덱스는 제곱 거리를 반환한다.
            similarity = 1 - float(distance) / 2
            if similarity < MIN_SIMILARITY:
                continue
            key = (doc.metadata.get("source", ""), doc.page_content)
            if key not in best or similarity > best[key][1]:
                best[key] = (doc, similarity)

    ranked = sorted(best.values(), key=lambda item: item[1], reverse=True)
    return [doc for doc, _ in ranked[:8]]


def answer_question(question: str, db: FAISS) -> ResponseDict:
    documents = search_documents(db, question)
    if not documents:
        return {
            "output_text": "제공된 문서에서 관련 정보를 찾을 수 없습니다. "
            "더 구체적인 키워드나 다른 표현으로 질문해 주세요.",
            "source_documents": [],
        }

    context = "\n\n".join(doc.page_content for doc in documents)
    prompt = PROMPT.format(context=context, input=question)
    model = ChatGoogleGenerativeAI(model=GEMINI_MODEL)
    answer = model.invoke(prompt).text.strip()
    if not answer:
        return {"output_text": "답변을 생성하지 못했습니다.", "source_documents": []}

    return {
        "output_text": answer,
        "source_documents": [
            {"source": doc.metadata.get("source", "출처 미상"), "content": doc.page_content}
            for doc in documents
        ],
    }


def show_sources(documents: list[ContextDocument]) -> None:
    if not documents:
        return
    st.markdown("---")
    st.markdown("**📚 참고 문서**")
    groups: dict[str, list[str]] = {}
    for doc in documents:
        groups.setdefault(doc["source"], []).append(doc["content"])
    for source, sections in groups.items():
        with st.expander(f"📄 {source} ({len(sections)}개 섹션)"):
            for number, content in enumerate(sections, 1):
                st.write(f"**섹션 {number}**")
                st.text(content)


def show_document_list(db: FAISS) -> None:
    sources = set()
    for doc_id in db.index_to_docstore_id.values():
        doc = db.docstore.search(doc_id)
        if isinstance(doc, Document) and doc.metadata.get("source"):
            sources.add(unicodedata.normalize("NFC", doc.metadata["source"]))
    st.sidebar.header("📚 학습된 문서 목록")
    for source in sorted(sources):
        st.sidebar.text(f"• {source.removesuffix('.pdf')}")


def main():
    st.set_page_config(page_title="늘봄학교 챗봇", page_icon=str(LOGO), layout="wide")
    image_base64 = base64.b64encode(LOGO.read_bytes()).decode("ascii")
    st.markdown(
        f"""
        <div style="display:flex; align-items:center; gap:10px; height:54px;margin-bottom:15px;">
            <img src="data:image/png;base64,{image_base64}" width="80" style="height:auto;"/>
            <span style="font-size:2.2em; font-weight:bold;">늘봄학교 챗봇</span>
        </div>
        """,
        unsafe_allow_html=True,
    )

    st.write("문의사항: 포항원동초등학교 교사 김지원")

    if not os.getenv("OPENAI_API_KEY"):
        st.error("문서 검색에 필요한 OPENAI_API_KEY를 설정해 주세요.")
        return
    if not (os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY")):
        st.error("답변 생성에 필요한 GOOGLE_API_KEY를 설정해 주세요.")
        return

    try:
        file_times = (
            (INDEX_DIR / "index.faiss").stat().st_mtime_ns,
            (INDEX_DIR / "index.pkl").stat().st_mtime_ns,
        )
        db = load_index(file_times)
    except FileNotFoundError:
        st.error("faiss_index에 index.faiss와 index.pkl 파일이 모두 필요합니다.")
        return
    except Exception:
        logger.exception("FAISS 인덱스 로드 실패")
        st.error("벡터DB를 읽지 못했습니다. 인덱스 파일과 OpenAI 설정을 확인해 주세요.")
        return

    show_document_list(db)
    if st.button("채팅 기록 지우기", key="clear_chat") or "messages" not in st.session_state:
        st.session_state.messages = [
            ChatMessage(role="assistant", content="무엇을 도와드릴까요?")
        ]

    messages: list[ChatMessage] = st.session_state.messages
    for message in messages:
        with st.chat_message(message["role"]):
            st.markdown(message["content"])
            show_sources(message.get("source_documents", []))

    prompt = st.chat_input("여기에 질문을 입력하세요...")
    if not prompt or not prompt.strip():
        return

    messages.append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)

    with st.chat_message("assistant"):
        try:
            with st.spinner("답변을 생성하고 있습니다..."):
                response: ResponseDict = answer_question(prompt, db)
        except Exception:
            logger.exception("문서 검색 또는 답변 생성 실패")
            response = {
                "output_text": "답변을 생성하지 못했습니다. API 설정과 연결 상태를 확인해 주세요.",
                "source_documents": [],
            }
        st.markdown(response["output_text"])
        show_sources(response["source_documents"])
        messages.append(
            {
                "role": "assistant",
                "content": response["output_text"],
                "source_documents": response["source_documents"],
            }
        )


if __name__ == "__main__":
    main()
