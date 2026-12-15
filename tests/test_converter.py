import logging
from contextlib import chdir
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, patch

import faiss
import pymupdf
from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings

from converter import pdf_converter_app as converter


SAMPLE_TEXT = "This PDF contains enough text for the converter to create one chunk."


def uploaded_file(data: bytes, name: str) -> BytesIO:
    upload = BytesIO(data)
    upload.name = name
    return upload


def sample_pdf(text: str = SAMPLE_TEXT) -> BytesIO:
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        if text:
            page.insert_text((40, 40), text)
        return uploaded_file(pdf.tobytes(), "sample.pdf")


class LocalEmbeddings(Embeddings):
    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self.embed_query(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        return [float(len(text)), 1.0]


class ConverterTests(TestCase):
    def mock_upload(self, upload: BytesIO) -> MagicMock:
        streamlit = self.enterContext(
            patch.object(converter, "st", new_callable=MagicMock)
        )
        streamlit.file_uploader.return_value = [upload]
        streamlit.button.return_value = True
        return streamlit

    def test_pdf_extraction_preserves_text_and_source(self):
        documents = converter.get_pdf_text([sample_pdf(f"{SAMPLE_TEXT}\n1")])
        chunks = converter.get_text_chunks(documents)
        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0].page_content, SAMPLE_TEXT)
        self.assertEqual(chunks[0].metadata["source"], "sample.pdf")

    def test_clean_pdf_text_normalizes_unicode_spaces(self):
        self.assertEqual(converter.clean_pdf_text("돌봄\u2003\xa0교실"), "돌봄 교실")

    def test_clean_pdf_text_keeps_paragraphs_while_joining_wrapped_lines(self):
        self.assertEqual(
            converter.clean_pdf_text("첫 줄\n둘째 줄\n\n다른 문단"),
            "첫 줄 둘째 줄\n\n다른 문단",
        )

    def test_short_text_leaves_no_chunks(self):
        self.assertEqual(converter.get_text_chunks([Document(page_content="짧은 글")]), [])

    def test_blank_pdf_reports_no_text_without_creating_embeddings(self):
        streamlit = self.mock_upload(sample_pdf(""))
        with patch.object(converter, "OpenAIEmbeddings") as embeddings:
            converter.main()
        embeddings.assert_not_called()
        streamlit.warning.assert_called_once()
        streamlit.success.assert_not_called()

    def test_invalid_pdf_reports_filename_without_creating_embeddings(self):
        streamlit = self.mock_upload(uploaded_file(b"invalid", "broken.pdf"))
        with patch.object(converter, "OpenAIEmbeddings") as embeddings:
            converter.main()
        embeddings.assert_not_called()
        self.assertIn("broken.pdf", streamlit.error.call_args.args[0])
        streamlit.success.assert_not_called()

    def test_image_renamed_as_pdf_is_rejected(self):
        with pymupdf.open() as pdf:
            png = pdf.new_page().get_pixmap().tobytes("png")
        upload = uploaded_file(png, "image.pdf")
        with self.assertRaisesRegex(ValueError, "image[.]pdf"):
            converter.get_pdf_text([upload])

    def test_encrypted_pdf_reports_that_password_is_required(self):
        with pymupdf.open() as pdf:
            pdf.new_page()
            data = pdf.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="test")
        upload = uploaded_file(data, "encrypted.pdf")
        with self.assertRaisesRegex(ValueError, "암호가 필요합니다"):
            converter.get_pdf_text([upload])

    def test_save_failure_keeps_existing_index_and_does_not_report_success(self):
        streamlit = self.mock_upload(sample_pdf())

        def fail_after_writing_index(_store, folder_path):
            (Path(folder_path) / "index.faiss").write_bytes(b"incomplete index")
            raise OSError("disk full")

        with TemporaryDirectory() as tmp_dir:
            index_dir = Path(tmp_dir) / "faiss_index"
            index_dir.mkdir()
            (index_dir / "index.faiss").write_bytes(b"existing index")
            (index_dir / "index.pkl").write_bytes(b"existing documents")
            with (
                chdir(tmp_dir),
                patch.object(converter, "INDEX_DIR", index_dir, create=True),
                patch.object(
                    converter, "OpenAIEmbeddings", return_value=LocalEmbeddings()
                ),
                patch.object(
                    converter.FAISS,
                    "save_local",
                    autospec=True,
                    side_effect=fail_after_writing_index,
                ),
                patch.object(logging.getLogger(converter.__name__), "exception"),
            ):
                converter.main()
            self.assertEqual((index_dir / "index.faiss").read_bytes(), b"existing index")
            self.assertEqual(
                (index_dir / "index.pkl").read_bytes(), b"existing documents"
            )
            self.assertEqual(
                sorted(p.name for p in index_dir.iterdir()), ["index.faiss", "index.pkl"]
            )

        streamlit.error.assert_called_once()
        streamlit.success.assert_not_called()

    def test_second_file_replace_failure_restores_first_file(self):
        index = b"previous index"
        documents = b"previous documents"
        replace = Path.replace

        def fail_on_docstore(path, target):
            if path.name == "index.pkl":
                raise PermissionError("document file is in use")
            return replace(path, target)

        with TemporaryDirectory() as tmp_dir:
            directory = Path(tmp_dir)
            (directory / "index.faiss").write_bytes(index)
            (directory / "index.pkl").write_bytes(documents)
            with (
                patch.object(converter, "INDEX_DIR", directory),
                patch.object(converter, "OpenAIEmbeddings", return_value=LocalEmbeddings()),
                patch.object(Path, "replace", fail_on_docstore),
                self.assertRaises(PermissionError),
            ):
                converter.save_vector_store([Document(page_content=SAMPLE_TEXT)])
            self.assertEqual((directory / "index.faiss").read_bytes(), index)
            self.assertEqual((directory / "index.pkl").read_bytes(), documents)

    def test_valid_pdf_creates_index_in_configured_directory(self):
        streamlit = self.mock_upload(sample_pdf())
        with TemporaryDirectory() as tmp_dir:
            index_dir = Path(tmp_dir) / "configured" / "faiss_index"
            with (
                chdir(tmp_dir),
                patch.object(converter, "INDEX_DIR", index_dir, create=True),
                patch.object(
                    converter, "OpenAIEmbeddings", return_value=LocalEmbeddings()
                ),
            ):
                converter.main()
            self.assertTrue((index_dir / "index.pkl").is_file())
            self.assertEqual(faiss.read_index(str(index_dir / "index.faiss")).ntotal, 1)
        streamlit.success.assert_called_once()
