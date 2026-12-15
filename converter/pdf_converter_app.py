import logging
import re
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

import pymupdf
import streamlit as st
from dotenv import load_dotenv
from langchain_community.vectorstores import FAISS
from langchain_core.documents import Document
from langchain_openai import OpenAIEmbeddings
from langchain_text_splitters import RecursiveCharacterTextSplitter

load_dotenv()

logger = logging.getLogger(__name__)
EMBEDDING_MODEL = "text-embedding-3-large"
INDEX_DIR = Path(__file__).resolve().parents[1] / "faiss_index"


def clean_pdf_text(text: str) -> str:
    """PDF 텍스트를 더 정교하게 정리하는 함수"""

    # 1. 페이지 번호, 헤더/푸터 패턴 제거
    text = re.sub(r"\n\s*\d+\s*\n", "\n", text)  # 페이지 번호
    text = re.sub(r"\n\s*-\s*\d+\s*-\s*\n", "\n", text)  # -1- 형태 페이지 번호

    # 2. 불필요한 공백 문자 정리
    text = re.sub(r"[\u00a0\u2000-\u200a\u202f\u3000]", " ", text)

    # 3. 하이픈으로 연결된 단어 처리 (한글의 경우)
    text = re.sub(r"(\S)-\n(\S)", r"\1\2", text)

    # 4. 문장 끝이 아닌 줄바꿈을 공백으로 치환
    # 한글 문장부호도 고려: ., !, ?, …, 다, 음, 임 등
    text = re.sub(r"(?<![.!?…다음임\n])\n(?=[가-힣A-Za-z])", " ", text)

    # 5. 연속 줄바꿈을 문단 구분으로 통합
    text = re.sub(r"\n{2,}", "\n\n", text)

    # 6. 여러 공백을 하나로 통합
    text = re.sub(r" {2,}", " ", text)

    return text.strip()


def get_pdf_text(pdf_docs) -> list[Document]:
    documents = []
    for pdf in pdf_docs:
        try:
            with pymupdf.open(stream=pdf.getvalue(), filetype="pdf") as doc:
                if not doc.is_pdf:
                    raise ValueError(f"'{pdf.name}' 파일은 PDF 형식이 아닙니다.")
                if doc.needs_pass:
                    raise ValueError(f"'{pdf.name}' 파일을 열려면 암호가 필요합니다.")
                full_text = "\n\n".join(page.get_text() for page in doc)
        except RuntimeError as exc:
            raise ValueError(
                f"'{pdf.name}' 파일에서 PDF 텍스트를 읽을 수 없습니다."
            ) from exc

        cleaned_text = clean_pdf_text(full_text)
        document = Document(page_content=cleaned_text, metadata={"source": pdf.name})
        documents.append(document)
    return documents


def get_text_chunks(documents: list[Document]) -> list[Document]:
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=1000,
        chunk_overlap=200,
        length_function=len,
        separators=[
            "\n\n",  # 문단 구분
            "\n",  # 줄바꿈
            ".",  # 문장 끝
            "!",  # 느낌표
            "?",  # 물음표
            "다.",  # 한글 문장 끝
            "음.",  # 한글 문장 끝
            "임.",  # 한글 문장 끝
            " ",  # 공백
            "",  # 문자 단위
        ],
        is_separator_regex=False,
    )

    chunks = splitter.split_documents(documents)

    # 너무 짧은 청크는 제거 (50자 미만)
    return [chunk for chunk in chunks if len(chunk.page_content.strip()) >= 50]


def save_vector_store(chunks: list[Document]) -> None:
    embeddings = OpenAIEmbeddings(model=EMBEDDING_MODEL)
    batch_size = 100
    vector_store = FAISS.from_documents(chunks[:batch_size], embedding=embeddings)
    for i in range(batch_size, len(chunks), batch_size):
        vector_store.add_documents(chunks[i : i + batch_size])

    # 두 파일을 모두 직렬화한 뒤 기존 인덱스를 교체합니다.
    INDEX_DIR.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".faiss-", dir=INDEX_DIR) as staging_dir:
        vector_store.save_local(staging_dir)
        staging = Path(staging_dir)
        index = INDEX_DIR / "index.faiss"
        backup = staging / "previous.faiss"
        if index.exists():
            shutil.copy2(index, backup)
        (staging / "index.faiss").replace(index)
        try:
            (staging / "index.pkl").replace(INDEX_DIR / "index.pkl")
        except OSError:
            # 두 번째 파일 교체가 실패하면 서로 다른 버전의 파일이 남지 않도록 복구한다.
            if backup.exists():
                backup.replace(index)
            else:
                index.unlink()
            raise


def main():
    st.set_page_config(page_title="PDF 벡터DB 변환기", page_icon="⬆️")

    st.title("PDF 문서를 벡터DB로 변환하기 ⬆️")
    st.write("PDF 파일을 업로드하여 FAISS 벡터DB로 변환하고 로컬에 저장합니다.")

    pdf_docs = st.file_uploader(
        "PDF 파일을 업로드하고 '변환 및 저장' 버튼을 클릭하세요",
        type="pdf",
        accept_multiple_files=True,
    )
    if not st.button("변환 및 저장"):
        return
    if not pdf_docs:
        st.warning("PDF 파일을 먼저 업로드해주세요.")
        return

    try:
        with st.spinner("PDF 텍스트를 읽는 중..."):
            documents = get_pdf_text(pdf_docs)
    except ValueError as exc:
        st.error(str(exc))
        return

    with st.spinner("텍스트를 청크로 분할하는 중..."):
        text_chunks = get_text_chunks(documents)
    if not text_chunks:
        st.warning("PDF에서 색인에 사용할 텍스트를 찾을 수 없습니다.")
        return

    try:
        with st.spinner("벡터DB를 생성 및 저장하는 중..."):
            save_vector_store(text_chunks)
    except Exception:
        logger.exception("FAISS 인덱스 생성 또는 저장 실패")
        st.error(
            "FAISS 벡터DB를 생성하거나 저장하지 못했습니다. "
            "API 키와 저장 권한을 확인해주세요."
        )
        return

    st.success("FAISS 벡터DB가 성공적으로 생성 및 저장되었습니다!")
    st.info("이제 채팅 앱에서 이 데이터를 사용할 수 있습니다.")


if __name__ == "__main__":
    main()
